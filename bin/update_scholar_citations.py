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

import requests
import yaml
from bs4 import BeautifulSoup


SCHOLAR_URL = "https://scholar.google.com/citations"
OUTPUT_FILE = Path("_data/citations.yml")
PAGE_SIZE = 100
MAX_ATTEMPTS = 3
FETCH_BUDGET_SECONDS = 180
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def retry_delay(retry_after, attempt):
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
    return 15 * 2 ** (attempt - 1)


def fetch_page(session, author_id, offset, deadline):
    params = {"user": author_id, "hl": "en", "pagesize": PAGE_SIZE}
    if offset:
        params["cstart"] = offset
    page = f"Scholar publication list (cstart={offset})"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"{page}: fetch time budget exhausted")
        print(f"Fetching {page}, attempt {attempt}/{MAX_ATTEMPTS}")
        retry_after = None
        try:
            with session.get(
                SCHOLAR_URL,
                params=params,
                timeout=(min(5, remaining), min(15, remaining)),
                allow_redirects=False,
            ) as response:
                if response.status_code == 200:
                    return response.content
                reason = f"HTTP {response.status_code}"
                if response.is_redirect:
                    location = urlsplit(response.headers["Location"]).path
                    raise RuntimeError(f"{page}: {reason} redirect to {location}")
                if response.status_code not in RETRYABLE_STATUS:
                    raise RuntimeError(f"{page}: {reason}")
                retry_after = response.headers.get("Retry-After")
        except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError) as exc:
            reason = f"{type(exc).__name__}: {exc}"

        if attempt == MAX_ATTEMPTS:
            raise RuntimeError(f"{page}: {reason} after {attempt} attempts")
        delay = retry_delay(retry_after, attempt)
        if delay >= deadline - time.monotonic():
            raise RuntimeError(f"{page}: {reason}; retry delay of {delay}s exceeds remaining fetch time")
        print(f"{page}: {reason}; retrying in {delay}s")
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
    papers = {}
    deadline = time.monotonic() + FETCH_BUDGET_SECONDS
    with requests.Session() as session:
        while True:
            offset = len(papers)
            html = fetch_page(session, author_id, offset, deadline)
            soup = BeautifulSoup(html, "html.parser")
            rows = soup.select("#gsc_a_b > tr")
            more = soup.select_one("button#gsc_bpf_more")
            if not rows or more is None:
                if soup.select_one("#captcha-form, #gs_captcha_f, .g-recaptcha"):
                    raise ValueError(f"Scholar returned a verification page (HTTP 200) at cstart={offset}")
                raise ValueError(f"Scholar returned HTTP 200 without a complete publication list at cstart={offset}")
            for row in rows:
                paper_id, paper = parse_publication(row, author_id)
                if paper_id in papers:
                    raise ValueError(f"repeated publication {paper_id} at cstart={offset}")
                papers[paper_id] = paper
            print(f"Read {len(rows)} publication(s) at cstart={offset}")
            if more.has_attr("disabled") or more.get("aria-disabled") == "true":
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
    if papers == existing.get("papers"):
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
