"""Offline regression tests for the Scholar updater. Run with python bin/test_update_scholar_citations.py."""

import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import yaml

import update_scholar_citations as updater


def response(status, html="", **headers):
    return httpx.Response(status, text=html, headers=headers)


def listing(key="first", count="", *, more=False):
    button = "" if more else "disabled"
    return response(200, f"""
        <table><tbody id="gsc_a_b"><tr class="gsc_a_tr">
          <td class="gsc_a_t"><a class="gsc_a_at" href="/citations?citation_for_view=AUTHOR:{key}">Paper {key}</a></td>
          <td class="gsc_a_c"><a class="gsc_a_ac">{count}</a></td><td class="gsc_a_y">2026</td>
        </tr></tbody></table><button id="gsc_bpf_more" {button}>Show more</button>
    """)


class CitationUpdaterTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        Path("_data").mkdir()
        Path("_data/socials.yml").write_text("scholar_userid: AUTHOR\n", encoding="utf-8")
        self.send = self.enterContext(patch.object(httpx.HTTPTransport, "handle_request"))
        self.sleep = self.enterContext(patch.object(updater.time, "sleep"))

    def test_single_page_needs_one_request_and_same_day_skips_fetch(self):
        self.send.side_effect = [listing()]
        updater.get_scholar_citations()
        data = yaml.safe_load(updater.OUTPUT_FILE.read_text())
        self.assertEqual(data["papers"]["AUTHOR:first"], {"title": "Paper first", "year": "2026", "citations": 0})
        updater.get_scholar_citations()
        self.send.assert_called_once()
        request = self.send.call_args.args[0]
        self.assertEqual(str(request.url), "https://scholar.google.com/citations?user=AUTHOR&hl=en&pagesize=100")
        self.assertIn("text/html", request.headers["accept"])

    def test_rate_limit_and_temporary_refusal_honor_retry_after(self):
        for status in (429, 403):
            with self.subTest(status=status):
                self.sleep.reset_mock()
                self.send.side_effect = [response(status, **{"Retry-After": "8"}), listing(count="1,234*")]
                papers = updater.fetch_publications("AUTHOR")
                self.sleep.assert_called_once_with(8)
                self.assertEqual(papers["AUTHOR:first"]["citations"], 1234)

    def test_timeout_then_success(self):
        self.send.side_effect = [httpx.ReadTimeout("test timeout"), listing()]
        self.assertIn("AUTHOR:first", updater.fetch_publications("AUTHOR"))
        self.sleep.assert_called_once_with(15)

    def test_no_changes_preserves_previous_date_and_file(self):
        old = b"metadata: {last_updated: '2020-01-01'}\npapers: {'AUTHOR:first': {title: Paper first, year: '2026', citations: 0}}\n"
        updater.OUTPUT_FILE.write_bytes(old)
        self.send.side_effect = [listing()]
        updater.get_scholar_citations()
        self.assertEqual(updater.OUTPUT_FILE.read_bytes(), old)

    def test_failures_preserve_original_file(self):
        old = b"metadata: {last_updated: '2020-01-01'}\npapers: {previous: {citations: 7}}\n"
        updater.OUTPUT_FILE.write_bytes(old)
        cases = [
            ([response(403)], "HTTP 403", []),
            ([response(403, **{"Retry-After": "invalid"})], "HTTP 403", []),
            ([response(403, **{"Retry-After": "0"})], "HTTP 403", []),
            ([response(403, **{"Retry-After": "5"})] * 2, "HTTP 403", [5]),
            ([response(302, Location="/sorry/?secret=private")], "redirect to /sorry/$", []),
            ([response(200, '<form id="captcha-form"></form>')], "verification page", []),
            ([response(200, "<html></html>")], "without a complete publication list", []),
            ([listing(more=True)], "more pages", []),
            ([listing()], "missing 1 known publication", []),
            ([listing(count="unavailable")], "invalid citation count", []),
            ([response(429, **{"Retry-After": "86400"})], "retry delay of 86400s", []),
            ([response(429), response(429), response(429)], "HTTP 429 after 3 attempts", [15, 30]),
        ]
        for replies, message, delays in cases:
            with self.subTest(message=message):
                self.send.reset_mock()
                self.sleep.reset_mock()
                self.send.side_effect = replies
                with self.assertRaisesRegex((ValueError, RuntimeError), message):
                    updater.get_scholar_citations()
                self.assertEqual(self.send.call_count, len(replies))
                self.assertEqual([call.args[0] for call in self.sleep.call_args_list], delays)
                self.assertEqual(updater.OUTPUT_FILE.read_bytes(), old)

    def test_duplicate_rows_are_rejected(self):
        html = listing().text
        row = html[html.index("<tr "):html.index("</tbody>")]
        self.send.side_effect = [response(200, html.replace("</tbody>", row + "</tbody>"))]
        with self.assertRaisesRegex(ValueError, "repeated publication"):
            updater.get_scholar_citations()
        self.assertFalse(updater.OUTPUT_FILE.exists())

    def test_retry_after_http_date(self):
        with patch.object(updater.time, "time", return_value=1.5):
            self.assertEqual(updater.retry_delay("Thu, 01 Jan 1970 00:00:12 GMT", 1), 11)


if __name__ == "__main__":
    unittest.main()
