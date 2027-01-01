import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import discover_seeds


class DiscoverSeedsTests(unittest.TestCase):
    def test_discover_adds_new_urls_and_skips_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            seeds_path.write_text("https://example.com/old\n", encoding="utf-8")
            index_path = Path(directory) / "prism-index.json"
            index_path.write_text(json.dumps({"docs": [{"url": "https://example.com/indexed"}]}), encoding="utf-8")

            fetchers = {
                "a": lambda: ["https://example.com/old", "https://example.com/new1", "https://example.com/new1#frag"],
                "b": lambda: ["https://example.com/indexed", "https://other.example/page"],
            }
            added = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=index_path,
                fetchers=fetchers,
                limit=10,
                dry_run=False,
            )
            self.assertEqual(added, ["https://example.com/new1", "https://other.example/page"])
            text = seeds_path.read_text(encoding="utf-8")
            self.assertIn("https://example.com/new1", text)
            self.assertIn("https://other.example/page", text)
            self.assertEqual(text.count("https://example.com/new1"), 1)

    def test_max_per_domain_limits_candidates(self):
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            fetchers = {
                "a": lambda: [
                    "https://example.com/one",
                    "https://example.com/two",
                    "https://example.com/three",
                    "https://example.com/four",
                ],
            }
            added = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers=fetchers,
                limit=10,
                max_per_domain=2,
                dry_run=True,
            )
            self.assertEqual(added, ["https://example.com/one", "https://example.com/two"])
            self.assertFalse(seeds_path.exists())

    def test_dry_run_does_not_write(self):
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            seeds_path.write_text("https://example.com/old\n", encoding="utf-8")
            before = seeds_path.read_text(encoding="utf-8")
            fetchers = {"a": lambda: ["https://example.com/new"]}
            discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers=fetchers,
                dry_run=True,
            )
            self.assertEqual(seeds_path.read_text(encoding="utf-8"), before)

    def test_failed_source_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            fetchers = {
                "bad": lambda: (_ for _ in ()).throw(RuntimeError("offline")),
                "good": lambda: ["https://example.com/good"],
            }
            added = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers=fetchers,
                dry_run=True,
            )
            self.assertEqual(added, ["https://example.com/good"])

    def test_strips_tracking_parameters(self):
        self.assertEqual(
            discover_seeds.normalize_url(
                "https://example.com/article?utm_source=x&utm_medium=y&b=2&fbclid=z&a=1"
                "&gclid=g&msclkid=m&mc_cid=c&mc_eid=e&igshid=i&_hsenc=h&yclid=y&ref_src=r"
            ),
            "https://example.com/article?a=1&b=2",
        )
        self.assertEqual(
            discover_seeds.normalize_url("/story/?ref=home#part", "https://example.com/news/"),
            "https://example.com/story",
        )
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            seeds_path.write_text("https://example.com/article\n", encoding="utf-8")
            fetchers = {
                "a": lambda: [
                    "https://example.com/article?utm_source=newsletter&utm_medium=email",
                    "https://example.com/article?fbclid=abc",
                    "https://example.com/other?utm_campaign=launch",
                ],
            }
            added = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers=fetchers,
                limit=10,
                dry_run=True,
            )
            self.assertEqual(added, ["https://example.com/other"])

    def test_fetch_gemini_urls_parses_grounding_and_resolves_redirects(self):
        captured = {}

        class FakeResponse:
            def __init__(self, payload, url):
                self.payload = payload
                self.url = url

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                return json.dumps(self.payload).encode("utf-8")

            def geturl(self):
                return self.url

        gemini_payload = {"steps": [
            {"type": "thought"},
            {"type": "model_output", "content": [{"type": "text", "text": "Summary.", "annotations": [
                {"type": "url_citation", "title": "Redirected", "url": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"},
                {"type": "url_citation", "title": "Direct", "url": "https://news.example/story?utm_source=x"},
                {"type": "url_citation", "title": "Duplicate", "url": "https://news.example/story"},
                {"type": "url_citation", "title": "Home", "url": "https://news.example/"},
                {"type": "image_annotation", "url": "https://news.example/photo.jpg"},
            ]}]},
        ]}

        def fake_urlopen(request, timeout=0):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            if url.endswith("/interactions"):
                captured["url"] = url
                captured["body"] = json.loads(request.data.decode("utf-8"))
                return FakeResponse(gemini_payload, url)
            return FakeResponse({}, "https://publisher.example/article")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_SEARCH_MODEL": "gemini-search-test"}, clear=False), \
             patch.object(discover_seeds.urllib.request, "urlopen", side_effect=fake_urlopen):
            urls = discover_seeds.fetch_gemini_urls(limit=10, query="usa yemen war")
        self.assertTrue(captured["url"].endswith("/interactions"))
        self.assertEqual(captured["body"]["model"], "gemini-search-test")
        self.assertEqual(captured["body"]["tools"], [{"type": "google_search"}])
        self.assertIn("usa yemen war", captured["body"]["input"])
        self.assertEqual(urls, ["https://publisher.example/article", "https://news.example/story"])

    def test_fetch_gemini_urls_returns_empty_without_key(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False), \
             patch.object(discover_seeds.urllib.request, "urlopen", side_effect=AssertionError("network should not run")):
            self.assertEqual(discover_seeds.fetch_gemini_urls(), [])

    def test_fetch_gemini_urls_rejects_direct_urls_without_article_path(self):
        payload = {"steps": [{"type": "model_output", "content": [{"type": "text", "annotations": [
            {"type": "url_citation", "title": "Home", "url": "https://news.example/"},
            {"type": "url_citation", "title": "Image", "url": "https://news.example/photo.jpg"},
        ]}]}]}

        class FakeResponse:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size=-1):
                return json.dumps(payload).encode("utf-8")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False), \
             patch.object(discover_seeds.urllib.request, "urlopen", return_value=FakeResponse()):
            self.assertEqual(discover_seeds.fetch_gemini_urls(query="x"), [])

    def test_default_gemini_query_uses_trending_topics(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trending.json"
            path.write_text(json.dumps({"topics": [
                {"label": "Yemen"}, {"query": "Python"}, {"label": "Yemen"}, {"label": ""},
                {"label": "Law"}, {"label": "Green"}, {"label": "Space"}, {"label": "Extra"},
            ]}), encoding="utf-8")
            query = discover_seeds.default_gemini_query(path)
            self.assertEqual(query, "Latest news and background about: Yemen, Python, Law, Green, Space")
            missing = discover_seeds.default_gemini_query(Path(directory) / "missing.json")
            self.assertEqual(missing, discover_seeds.DEFAULT_GEMINI_QUERY)

    def test_default_fetchers_includes_gemini_source(self):
        groups = discover_seeds.default_fetchers(gemini_query="test query")
        self.assertIn("gemini", groups)

    def test_rejects_non_html_and_non_article_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            fetchers = {
                "a": lambda: [
                    "https://example.com/article",
                    "https://example.com/file.pdf",
                    "https://example.com/photo.jpg",
                    "https://example.com/archive.zip",
                    "https://example.com/style.css",
                    "https://example.com/feed.xml",
                    "https://example.com/",
                    "https://example.com/login",
                    "https://example.com/search?q=python",
                    "https://example.com/tag/python",
                    "https://example.com/category/news",
                    "https://example.com/privacy",
                    "mailto:user@example.com",
                    "javascript:alert(1)",
                    "ftp://example.com/file.html",
                ],
            }
            added = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers=fetchers,
                limit=100,
                dry_run=True,
            )
            self.assertEqual(added, ["https://example.com/article"])

    def test_avoids_low_value_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            fetchers = {
                "a": lambda: [
                    "https://example.com/",
                    "https://example.com/login",
                    "https://example.com/account/settings",
                    "https://example.com/search?q=hello",
                    "https://example.com/tag/python",
                    "https://example.com/category/news",
                    "https://example.com/archive/2024",
                    "https://example.com/page/2",
                    "https://example.com/privacy",
                    "https://example.com/terms",
                    "https://example.com/about",
                    "https://example.com/contact",
                    "https://example.com/help",
                    "https://example.com/good/article?id=42",
                    "https://example.com/good/page.html",
                ],
            }
            added = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers=fetchers,
                limit=100,
                dry_run=True,
            )
            self.assertEqual(
                added,
                ["https://example.com/good/article?id=42", "https://example.com/good/page.html"],
            )

    def test_extract_links_resolves_and_filters(self):
        html = (
            '<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head>'
            '<body><a href="/article/one?utm_source=x#top">one</a>'
            '<a href="https://other.example/story">two</a>'
            '<a href="/photo.jpg">img</a><a href="mailto:a@b.c">mail</a></body></html>'
        )
        links = discover_seeds.extract_links(html, "https://example.com/page")
        self.assertEqual(links, ["https://example.com/article/one", "https://other.example/story"])
        self.assertEqual(discover_seeds.feed_links(html, "https://example.com/page"), ["https://example.com/feed.xml"])

    def test_sitemap_and_feed_parsing_and_malformed_xml(self):
        sitemap = (
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            '<url><loc>https://example.com/a</loc></url>'
            '<url><loc>https://example.com/sitemap-1.xml</loc></url></urlset>'
        )
        pages, maps = discover_seeds.parse_sitemap(sitemap)
        self.assertEqual(pages, ["https://example.com/a"])
        self.assertEqual(maps, ["https://example.com/sitemap-1.xml"])
        self.assertEqual(discover_seeds.parse_sitemap("{bad xml"), ([], []))

        rss = '<rss><channel><item><link>https://example.com/rss-item</link></item></channel></rss>'
        atom = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><link rel="alternate" href="https://example.com/atom-item"/></entry></feed>'
        self.assertEqual(discover_seeds.parse_feed(rss), ["https://example.com/rss-item"])
        self.assertEqual(discover_seeds.parse_feed(atom), ["https://example.com/atom-item"])
        self.assertEqual(discover_seeds.parse_feed("<rss><channel>"), [])

    def test_seed_site_candidates_prefers_new_domains(self):
        pages = {
            "https://example.com/seed": {
                "url": "https://example.com/seed",
                "content_type": "text/html",
                "text": '<a href="https://example.com/local">l</a><a href="https://new.example/post">n</a>',
            },
            "https://example.com/sitemap.xml": {
                "url": "https://example.com/sitemap.xml",
                "content_type": "application/xml",
                "text": '<urlset><url><loc>https://example.com/from-map</loc></url></urlset>',
            },
            "https://example.com/feed.xml": {
                "url": "https://example.com/feed.xml",
                "content_type": "application/rss+xml",
                "text": '<rss><channel><item><link>https://example.com/from-feed</link></item></channel></rss>',
            },
        }

        class FakeFetcher:
            def allowed(self, url):
                return True

            def sitemaps_for(self, url):
                return []

            def get(self, url, accept=None):
                return pages.get(url)

        links = discover_seeds.seed_site_candidates(FakeFetcher(), ["https://example.com/seed"])
        self.assertEqual(links[0], "https://new.example/post")
        expected_order = [
            "https://new.example/post",
            "https://example.com/local",
            "https://example.com/from-map",
            "https://example.com/from-feed",
        ]
        self.assertEqual(links, expected_order)

    def test_seed_site_discovery_time_budget_stops_early(self):
        import time

        class SlowFetcher:
            def __init__(self):
                self.requested = []

            def allowed(self, url):
                return True

            def sitemaps_for(self, url):
                return []

            def get(self, url, accept=None):
                self.requested.append(url)
                time.sleep(0.02)
                return None

        fetcher = SlowFetcher()
        seeds = ["https://a.example/seed", "https://b.example/seed", "https://c.example/seed"]
        started = time.monotonic()
        links = discover_seeds.seed_site_candidates(
            fetcher, seeds, max_sites=3, time_budget=0.01
        )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.5)
        self.assertTrue(fetcher.requested)
        self.assertNotIn("https://c.example/seed", fetcher.requested)
        self.assertEqual(links, [])

    def test_frontier_unique_constraint_and_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            from frontier import Frontier
            with Frontier(Path(directory) / "frontier.db") as frontier:
                self.assertTrue(frontier.add("https://example.com/a", source="manual"))
                self.assertFalse(frontier.add("https://example.com/a", source="auto"))
                self.assertTrue(frontier.add("https://example.com/b", source="auto"))
                self.assertEqual(frontier.stats(), {"manual": 1, "auto": 1})
                self.assertEqual(frontier.auto_domain_counts(), {"example.com": 1})

    def test_auto_block_ends_at_blank_line_or_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            seeds_path = Path(directory) / "seeds.txt"
            seeds_path.write_text(
                "https://manual.example/one\n"
                "\n# Auto-discovered seeds (2026-01-01 00:00 UTC)\n"
                "https://auto.example/a\n"
                "\n"
                "https://manual.example/after-blank\n"
                "# ---- Manual seeds ----\n"
                "https://manual.example/after-marker\n",
                encoding="utf-8",
            )
            entries = dict(discover_seeds.read_seed_entries(seeds_path))
            self.assertEqual(entries["https://manual.example/one"], "manual")
            self.assertEqual(entries["https://auto.example/a"], "auto")
            self.assertEqual(entries["https://manual.example/after-blank"], "manual")
            self.assertEqual(entries["https://manual.example/after-marker"], "manual")

            # A manual URL after the auto block must not use up its domain quota.
            db_path = Path(directory) / "frontier.db"
            added = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers={"a": lambda: ["https://manual.example/new"]},
                limit=10,
                max_per_domain=1,
                db_path=db_path,
            )
            self.assertEqual(added, ["https://manual.example/new"])
            from frontier import Frontier
            with Frontier(db_path) as frontier:
                self.assertEqual(frontier.auto_domain_counts().get("manual.example"), 1)
                self.assertEqual(frontier.auto_domain_counts().get("auto.example"), 1)

    def test_db_dedupe_and_persistent_domain_quota(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            seeds_path = directory / "seeds.txt"
            seeds_path.write_text("https://example.com/seed\n", encoding="utf-8")
            db_path = directory / "frontier.db"
            first = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers={"a": lambda: ["https://example.com/one", "https://example.com/two"]},
                limit=10,
                max_per_domain=1,
                db_path=db_path,
            )
            self.assertEqual(first, ["https://example.com/one"])
            self.assertIn("# Auto-discovered seeds", seeds_path.read_text(encoding="utf-8"))

            second = discover_seeds.discover_seeds(
                seeds_path=seeds_path,
                index_path=None,
                fetchers={"a": lambda: ["https://example.com/one", "https://example.com/three", "https://other.example/x"]},
                limit=10,
                max_per_domain=1,
                db_path=db_path,
            )
            # example.com already has one auto URL, so it keeps its quota.
            self.assertEqual(second, ["https://other.example/x"])
            from frontier import Frontier
            with Frontier(db_path) as frontier:
                self.assertEqual(frontier.stats(), {"manual": 1, "auto": 2})


if __name__ == "__main__":
    unittest.main()
