"""Offline regression tests for the Scholar updater. Run with python bin/test_update_scholar_citations.py."""

import unittest
from contextlib import chdir
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import requests
import yaml

import update_scholar_citations as updater


def response(status, html="", **headers):
    result = requests.Response()
    result.status_code = status
    result.raw = BytesIO(html.encode("utf-8"))
    result.headers.update(headers)
    return result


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
        self.get = self.enterContext(patch.object(requests.Session, "get"))
        self.sleep = self.enterContext(patch.object(updater.time, "sleep"))

    def test_single_page_needs_one_request_and_same_day_skips_fetch(self):
        self.get.side_effect = [listing()]
        updater.get_scholar_citations()
        data = yaml.safe_load(updater.OUTPUT_FILE.read_text())
        self.assertEqual(data["papers"]["AUTHOR:first"], {"title": "Paper first", "year": "2026", "citations": 0})
        updater.get_scholar_citations()
        self.get.assert_called_once()

    def test_pagination_and_rate_limit_retry_use_correct_offset(self):
        self.get.side_effect = [
            listing(more=True),
            response(429, **{"Retry-After": "8"}),
            listing("second", "1,234*"),
        ]
        updater.get_scholar_citations()
        offsets = [call.kwargs["params"].get("cstart", 0) for call in self.get.call_args_list]
        self.assertEqual(offsets, [0, 1, 1])
        self.sleep.assert_called_once_with(8)
        data = yaml.safe_load(updater.OUTPUT_FILE.read_text())
        self.assertEqual(data["papers"]["AUTHOR:second"]["citations"], 1234)

    def test_no_changes_preserves_previous_date_and_file(self):
        old = b"metadata: {last_updated: '2020-01-01'}\npapers: {'AUTHOR:first': {title: Paper first, year: '2026', citations: 0}}\n"
        updater.OUTPUT_FILE.write_bytes(old)
        self.get.side_effect = [listing()]
        updater.get_scholar_citations()
        self.assertEqual(updater.OUTPUT_FILE.read_bytes(), old)

    def test_failures_preserve_original_file(self):
        old = b"metadata: {last_updated: '2020-01-01'}\npapers: {previous: {citations: 7}}\n"
        updater.OUTPUT_FILE.write_bytes(old)
        cases = [
            ([listing(more=True), response(200, '<form id="captcha-form"></form>')], "verification page", []),
            ([listing(more=True), listing()], "repeated publication", []),
            ([listing(count="unavailable")], "invalid citation count", []),
            ([response(429, **{"Retry-After": "86400"})], "retry delay of 86400s", []),
            ([response(429), response(429), response(429)], "HTTP 429 after 3 attempts", [15, 30]),
        ]
        for replies, message, delays in cases:
            with self.subTest(message=message):
                self.get.reset_mock()
                self.sleep.reset_mock()
                self.get.side_effect = replies
                with self.assertRaisesRegex((ValueError, RuntimeError), message):
                    updater.get_scholar_citations()
                self.assertEqual(self.get.call_count, len(replies))
                self.assertEqual([call.args[0] for call in self.sleep.call_args_list], delays)
                self.assertEqual(updater.OUTPUT_FILE.read_bytes(), old)

    def test_retry_after_http_date(self):
        with patch.object(updater.time, "time", return_value=1.5):
            self.assertEqual(updater.retry_delay("Thu, 01 Jan 1970 00:00:12 GMT", 1), 11)


if __name__ == "__main__":
    unittest.main()
