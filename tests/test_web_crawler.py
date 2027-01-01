import gzip
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import web_crawler


class WebCrawlerTests(unittest.TestCase):
    def test_read_seeds_ignores_blank_and_comments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "seeds.txt"
            path.write_text("# comment\n\nhttps://example.com/a\nhttps://example.com/b  \n", encoding="utf-8")
            self.assertEqual(web_crawler.read_seeds(path), ["https://example.com/a", "https://example.com/b"])

    def test_page_from_result_skips_noindex_and_uses_same_host_canonical(self):
        html = ("<html><head><title>Crawl page</title>"
                "<link rel='canonical' href='https://docs.example.org/canonical'></head><body><main>"
                "<p>This crawl page explains how Crawl4AI and Crawlee feed the Prism indexer.</p>"
                "</main></body></html>")
        page = web_crawler.page_from_result("https://docs.example.org/landing", html)
        self.assertEqual(page["url"], "https://docs.example.org/canonical")
        self.assertEqual(page["domain"], "docs.example.org")
        noindex = html.replace("<head>", "<head><meta name='robots' content='noindex'>")
        self.assertIsNone(web_crawler.page_from_result("https://docs.example.org/landing", noindex))

    def test_crawl_rejects_unknown_engine(self):
        with self.assertRaises(ValueError):
            web_crawler.crawl(["https://example.com"], engine="unknown")

    def test_browser_channel_honors_environment(self):
        with patch.dict(os.environ, {"PRISM_BROWSER_CHANNEL": "chrome"}, clear=False):
            self.assertEqual(web_crawler.browser_channel(), "chrome")

    def test_browser_channel_none_without_installed_browser_on_non_windows(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(os, "name", "posix"):
                self.assertIsNone(web_crawler.browser_channel())

    def test_commoncrawl_index_url_and_parse(self):
        url = web_crawler.commoncrawl_index_url(
            "https://index.commoncrawl.org/CC-MAIN-2026-51-index",
            "https://en.wikipedia.org/wiki/Photosynthesis?x=1")
        self.assertIn("CC-MAIN-2026-51-index", url)
        self.assertIn("output=json", url)
        self.assertIn("matchType=exact", url)
        self.assertIn("en.wikipedia.org%2Fwiki%2FPhotosynthesis%3Fx%3D1", url)
        lines = (json.dumps({"url": "https://example.org/a", "filename": "crawl-data/x.warc.gz",
                             "offset": "10", "length": "20"}) + "\n"
                 + "not json\n"
                 + json.dumps({"url": "https://example.org/b"}) + "\n")
        records = web_crawler.parse_commoncrawl_index(lines)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["url"], "https://example.org/a")

    def test_commoncrawl_wet_url_maps_warc_path(self):
        self.assertEqual(
            web_crawler.commoncrawl_wet_url(
                "crawl-data/CC-MAIN-2026-51/segments/1/warc/CC-MAIN-1.warc.gz", 10, 20),
            "https://data.commoncrawl.org/crawl-data/CC-MAIN-2026-51/segments/1/wet/CC-MAIN-1.wet.gz",
        )

    def test_parse_wet_record_reads_title_text_and_date(self):
        wet = ("WARC/1.0\r\n"
               "WARC-Type: conversion\r\n"
               "WARC-Target-URI: https://en.wikipedia.org/wiki/Photosynthesis\r\n"
               "WARC-Date: 2026-12-02T10:00:00Z\r\n"
               "WARC-Identified-Content-Language: eng\r\n\r\n"
               "Photosynthesis - Wikipedia\n"
               "Photosynthesis is the process by which plants make food.\n"
               "It uses sunlight and water.\n\r\n")
        page = web_crawler.parse_wet_record(gzip.compress(wet.encode("utf-8")))
        self.assertEqual(page["url"], "https://en.wikipedia.org/wiki/Photosynthesis")
        self.assertEqual(page["domain"], "en.wikipedia.org")
        self.assertEqual(page["title"], "Photosynthesis - Wikipedia")
        self.assertIn("plants make food", page["description"])
        self.assertIn("sunlight and water", page["text"])
        self.assertEqual(page["published"], "2026-12-02")
        self.assertEqual(page["language"], "en")
        self.assertIsNone(web_crawler.parse_wet_record(b"", "https://example.org"))
        self.assertIsNone(web_crawler.parse_wet_record(b"not a wet record", "https://example.org"))

    def test_crawl_commoncrawl_uses_index_and_wet_records(self):
        cdx = json.dumps({"url": "https://example.org/a", "filename": "crawl-data/CC-MAIN-1/segments/1/warc/x.warc.gz",
                          "offset": "5", "length": "9", "status": "200", "mime": "text/html"}) + "\n"
        wet = gzip.compress(("WARC/1.0\r\nWARC-Type: conversion\r\n"
                             "WARC-Target-URI: https://example.org/a\r\n"
                             "WARC-Date: 2026-12-02T10:00:00Z\r\n\r\n"
                             "Example title\nExample body text for indexing.\r\n").encode("utf-8"))

        class FakeResponse:
            def __init__(self, data):
                self.data = data
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size=-1):
                return self.data

        def fake_urlopen(request, timeout=0):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            if "collinfo.json" in url:
                return FakeResponse(json.dumps([{"cdx-api": web_crawler.CC_INDEX_BASE + "/CC-MAIN-1-index"}]).encode())
            if "CC-MAIN-1-index" in url:
                return FakeResponse(cdx.encode())
            return FakeResponse(wet)

        with patch.object(web_crawler.urllib.request, "urlopen", side_effect=fake_urlopen):
            result = web_crawler.crawl(["https://example.org/a"], engine="commoncrawl")
        self.assertEqual(result["crawler"], "commoncrawl")
        self.assertEqual(len(result["pages"]), 1)
        self.assertEqual(result["pages"][0]["url"], "https://example.org/a")
        self.assertEqual(result["pages"][0]["title"], "Example title")
        self.assertEqual(result["stats"]["crawled"], 1)

    def test_crawl_commoncrawl_handles_index_failure(self):
        with patch.object(web_crawler.urllib.request, "urlopen", side_effect=OSError("offline")):
            result = web_crawler.crawl(["https://example.org/a"], engine="commoncrawl")
        self.assertEqual(result["pages"], [])
        self.assertEqual(len(result["failures"]), 1)
        self.assertIn("Common Crawl index unavailable", result["failures"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
