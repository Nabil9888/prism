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


if __name__ == "__main__":
    unittest.main()
