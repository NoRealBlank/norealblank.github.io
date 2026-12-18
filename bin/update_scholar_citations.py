#!/usr/bin/env python3

import math
import re
import sys
import time
from datetime import date, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

import httpx
import yaml
from bs4 import BeautifulSoup
from scholarly import ProxyGenerator


SCHOLAR_URL = "https://scholar.google.com/citations"
OUTPUT_FILE = Path("_data/citations.yml")
PAGE_SIZE = 100
MAX_ATTEMPTS = 3
FETCH_BUDGET_SECONDS = 180
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def retry_delay(retry_after, attempt, *, require_header=False):
    """Retry-After can specify either seconds or an HTTP date."""
    if retry_after:
        value = retry_after.strip()
        if re.fullmatch(r"[0-9]+", value):
            return int(value)
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(0, math.ceil(retry_at.timestamp() - time.time()))
        except (ValueError, TypeError, OverflowError):
            pass
    return None if require_header else 15 * 2 ** (attempt - 1)


def fetch_page(session, author_id):
    params = {"user": author_id, "hl": "en", "pagesize": PAGE_SIZE}
    deadline = time.monotonic() + FETCH_BUDGET_SECONDS
    for attempt in range(1, MAX_ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Scholar fetch time budget exhausted")
        print(f"Fetching Scholar publication list, attempt {attempt}/{MAX_ATTEMPTS}")
        try:
            response = session.get(
                SCHOLAR_URL,
                params=params,
                timeout=httpx.Timeout(min(15, remaining), connect=min(5, remaining)),
                follow_redirects=False,
            )
        except httpx.TransportError as exc:
            reason = type(exc).__name__
            delay = retry_delay(None, attempt)
        else:
            status = response.status_code
            if status == 200:
                return response.content
            reason = f"HTTP {status}"
            if response.is_redirect:
                location = urlsplit(response.headers.get("Location", "")).path
                raise RuntimeError(f"Scholar {reason} redirect to {location}")
            retry_after = response.headers.get("Retry-After")
            if status == 403:
                # Only retry a refusal once, and only if the server specifies a future time.
                delay = retry_delay(retry_after, attempt, require_header=True)
                if attempt != 1 or not delay:
                    raise RuntimeError("Scholar HTTP 403: access denied; keeping existing citations")
            elif status in RETRYABLE_STATUS:
                delay = retry_delay(retry_after, attempt)
            else:
                raise RuntimeError(f"Scholar {reason}")

        if attempt == MAX_ATTEMPTS:
            raise RuntimeError(f"Scholar {reason} after {attempt} attempts")
        if delay >= deadline - time.monotonic():
            raise RuntimeError(f"Scholar {reason}: retry delay of {delay}s exceeds remaining fetch time")
        print(f"Scholar {reason}; retrying in {delay}s")
        time.sleep(delay)


def parse_publication(row, author_id):
    link = row.select_one("a.gsc_a_at[href]")
    citation_cell = row.select_one("td.gsc_a_c")
    year_cell = row.select_one("td.gsc_a_y")
    if link is None or citation_cell is None or year_cell is None:
        raise ValueError("incomplete publication row")
    title = link.get_text(" ", strip=True)
    query = parse_qs(urlsplit(link["href"]).query)
    paper_id = query.get("citation_for_view", [""])[0]
    owner, _, publication = paper_id.partition(":")
    if not title or owner != author_id or not publication:
        raise ValueError(f"missing title or invalid publication ID {paper_id!r}")

    # Scholar leaves the count blank for an uncited paper and sometimes marks a count with '*'.
    count = citation_cell.get_text(strip=True)
    if count and not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\*?", count):
        raise ValueError(f"invalid citation count {count!r} for {paper_id}")
    return paper_id, {
        "title": title,
        "year": year_cell.get_text(strip=True) or "Unknown Year",
        "citations": int(count.removesuffix("*").replace(",", "")) if count else 0,
    }


def fetch_publications(author_id):
    # Use scholarly's default HTTP client without configuring a proxy. Fetch the
    # profile once instead of loading basics, coauthors and publications separately.
    client = ProxyGenerator()
    with client.get_session() as session:
        html = fetch_page(session, author_id)

    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one("#captcha-form, #gs_captcha_f, .g-recaptcha"):
        raise ValueError("Scholar returned a verification page (HTTP 200)")
    rows = soup.select("#gsc_a_b > tr")
    more = soup.select_one("button#gsc_bpf_more")
    if not rows or more is None:
        raise ValueError("Scholar returned HTTP 200 without a complete publication list")
    # Scholar's robots.txt disallows cstart queries. Never publish a partial list.
    if not more.has_attr("disabled") and more.get("aria-disabled") != "true":
        raise ValueError("Scholar has more pages; keeping existing citations")

    papers = {}
    for row in rows:
        paper_id, paper = parse_publication(row, author_id)
        if paper_id in papers:
            raise ValueError(f"repeated publication {paper_id}")
        papers[paper_id] = paper
    print(f"Read {len(papers)} publication(s)")
    return papers


def get_scholar_citations():
    socials = yaml.safe_load(Path("_data/socials.yml").read_text(encoding="utf-8")) or {}
    author_id = socials.get("scholar_userid")
    if not author_id:
        raise ValueError("missing scholar_userid in _data/socials.yml")

    existing = {}
    if OUTPUT_FILE.exists():
        existing = yaml.safe_load(OUTPUT_FILE.read_text(encoding="utf-8")) or {}
    today = date.today().isoformat()
    if existing.get("papers") and str(existing.get("metadata", {}).get("last_updated")) == today:
        print("Citations already updated today; skipping fetch.")
        return

    papers = fetch_publications(author_id)
    previous = existing.get("papers") or {}
    missing = previous.keys() - papers.keys()
    if missing:
        raise ValueError(f"Scholar list is missing {len(missing)} known publication(s); keeping existing citations")
    if papers == previous:
        print("No changes in citation data.")
        return
    data = {"metadata": {"last_updated": today}, "papers": papers}
    with TemporaryDirectory(dir=OUTPUT_FILE.parent, prefix=".citations-") as temp:
        pending = Path(temp) / OUTPUT_FILE.name
        pending.write_text(yaml.safe_dump(data, width=1000), encoding="utf-8")
        pending.replace(OUTPUT_FILE)
    print(f"Saved {len(papers)} publication(s) to {OUTPUT_FILE}")


if __name__ == "__main__":
    try:
        get_scholar_citations()
    except Exception as exc:
        sys.exit(f"Citation update failed: {exc}")
