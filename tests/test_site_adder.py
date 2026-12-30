import json
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest.mock import patch

import indexer
import site_adder


def make_page(url, title, description, text=""):
    host = url.split("/")[2].replace("www.", "")
    return {"url": url, "domain": host, "title": title, "description": description,
            "text": text, "published": "", "fetched_at": "2026-12-30T00:00:00+00:00"}


class FakeResponse:
    def __init__(self, body, url="", content_type="text/html; charset=utf-8", status=200):
        self._body = body.encode("utf-8") if isinstance(body, str) else body
        self.status = status
        self._url = url
        self.headers = Message()
        self.headers["Content-Type"] = content_type

    def read(self, size=-1):
        return self._body if size is None or size < 0 else self._body[:size]

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SiteAdderTests(unittest.TestCase):
    def test_normalize_url_adds_scheme_and_drops_tracking(self):
        self.assertEqual(site_adder.normalize_url("example.com/page?utm_source=x"),
                         "https://example.com/page")
        self.assertEqual(site_adder.normalize_url("http://example.com"), "http://example.com/")
        with self.assertRaises(site_adder.AddSiteError):
            site_adder.normalize_url("")
        with self.assertRaises(site_adder.AddSiteError):
            site_adder.normalize_url("ftp://example.com/file")

    def test_merge_page_adds_postings_and_rejects_duplicates(self):
        base = indexer.build_index([make_page("https://a.example/", "Alpha", "Alpha page about prism search with enough text.")])
        page = make_page("https://b.example/guide", "New Guide",
                         "A new guide about indexing websites with the Prism search engine.")
        added, _ = site_adder.merge_page(base, page)
        self.assertTrue(added)
        self.assertEqual(base["doc_count"], 2)
        self.assertEqual(base["lengths"][1] > 0, True)
        self.assertIn(1, {entry[0] for entry in base["postings"]["index"]})
        again, message = site_adder.merge_page(base, page)
        self.assertFalse(again)
        self.assertIn("already", message)

    def test_add_site_fetches_merges_and_records_seed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index_path = root / "prism-index.json"
            seeds_path = root / "seeds.txt"
            seeds_path.write_text("https://a.example/\r\n", encoding="utf-8")
            index_path.write_text(json.dumps(indexer.build_index(
                [make_page("https://a.example/", "Alpha", "Alpha page about prism search with enough text.")]
            )), encoding="utf-8")

            def fake_fetch(url):
                return make_page("https://b.example/guide", "New Guide",
                                 "A new guide about indexing websites with the Prism search engine.")

            result = site_adder.add_site("b.example/guide", index_path=index_path,
                                         seeds_path=seeds_path, fetch=fake_fetch)
            self.assertTrue(result["ok"])
            self.assertEqual(result["doc_count"], 2)
            data = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(data["doc_count"], 2)
            self.assertEqual(data["docs"][-1]["url"], "https://b.example/guide")
            self.assertIn("https://b.example/guide", seeds_path.read_text(encoding="utf-8"))

    def test_add_sites_handles_a_batch_one_per_line(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index_path = root / "prism-index.json"
            seeds_path = root / "seeds.txt"
            index_path.write_text(json.dumps(indexer.build_index(
                [make_page("https://a.example/", "Alpha", "Alpha page about prism search with enough text.")]
            )), encoding="utf-8")
            pages = {
                "https://b.example/one": make_page("https://b.example/one", "One",
                                                   "First batch page about indexing websites with Prism search."),
                "https://c.example/two": make_page("https://c.example/two", "Two",
                                                   "Second batch page about indexing websites with Prism search."),
            }

            def fake_fetch(url):
                if url not in pages:
                    raise site_adder.AddSiteError("The site returned HTTP 404.")
                return pages[url]

            result = site_adder.add_sites("b.example/one\nhttps://bad.example/missing\nc.example/two\n",
                                          index_path=index_path, seeds_path=seeds_path, fetch=fake_fetch)
            self.assertEqual(result["added"], 2)
            self.assertEqual(result["failed"], 1)
            self.assertEqual([item["ok"] for item in result["results"]], [True, False, True])
            self.assertIn("404", result["results"][1]["message"])
            data = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(data["doc_count"], 3)
            seeds = seeds_path.read_text(encoding="utf-8")
            self.assertIn("https://b.example/one", seeds)
            self.assertIn("https://c.example/two", seeds)
            self.assertNotIn("bad.example", seeds)


class RobotsTests(unittest.TestCase):
    def test_robots_disallow_blocks_page_download(self):
        calls = []

        def fake_urlopen(request, timeout=None):
            url = request.full_url
            calls.append(url)
            if url.endswith("/robots.txt"):
                return FakeResponse("User-agent: *\nDisallow: /private\n",
                                    url=url, content_type="text/plain; charset=utf-8")
            if url.endswith("/private/page"):
                raise AssertionError("page must not be downloaded when robots.txt blocks it")
            return FakeResponse("<html><head><title>Open</title>"
                                "<meta name='description' content='An open page with enough text for the Prism index.'>"
                                "</head><body><main><p>This open page has enough text for the Prism index."
                                " It explains how the site adder checks robots.txt, downloads one page, and"
                                " merges the page into the Prism search index without a full rebuild.</p>"
                                "</main></body></html>", url=url)

        with patch("site_adder.urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(site_adder.AddSiteError) as ctx:
                site_adder.fetch_page("https://example.org/private/page")
            self.assertIn("robots.txt", str(ctx.exception))
            page = site_adder.fetch_page("https://example.org/open/page")
            self.assertEqual(page["title"], "Open")

        self.assertEqual(calls[0], "https://example.org/robots.txt")
        self.assertNotIn("https://example.org/private/page", calls)

    def test_robots_allows_page_when_file_is_missing(self):
        def fake_urlopen(request, timeout=None):
            if request.full_url.endswith("/robots.txt"):
                raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
            return FakeResponse("ok", url=request.full_url)

        with patch("site_adder.urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertTrue(site_adder.robots_allowed("https://example.org/page"))

    def test_robots_uses_crawler_user_agent_and_honors_its_group(self):
        seen_agents = []

        def fake_urlopen(request, timeout=None):
            seen_agents.append(request.get_header("User-agent"))
            body = ("User-agent: *\nAllow: /\n\n"
                    "User-agent: PrismCrawler\nDisallow: /\n")
            return FakeResponse(body, url=request.full_url, content_type="text/plain; charset=utf-8")

        with patch("site_adder.urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertFalse(site_adder.robots_allowed("https://example.org/doc"))
        self.assertIn("PrismCrawler", seen_agents[0] or "")


if __name__ == "__main__":
    unittest.main()
