import tempfile
import unittest
from pathlib import Path

import server


class SearchEngineTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.previous_db = server.DB_PATH
        server.DB_PATH = Path(self.tempdir.name) / "test.db"
        server.init_db()

    def tearDown(self):
        server.DB_PATH = self.previous_db
        self.tempdir.cleanup()

    def add(self, url, domain, title, content, source_type="unknown", published=""):
        server.CrawlManager._save_page({
            "url": url,
            "domain": domain,
            "title": title,
            "description": "Research notes",
            "content": content,
            "published": published,
            "content_hash": f"{domain}-{title}",
            "source_type": source_type,
        })

    def test_parser_extracts_page_text_and_links_without_navigation(self):
        parser = server.PageParser("https://example.org/topic/")
        parser.feed("""<html><head><title>Topic evidence</title>
          <meta name='description' content='A short description'></head>
          <body><nav>Navigation noise</nav><main><p>Primary evidence and context.</p>
          <a href='/source'>Original source</a></main><script>hidden()</script></body></html>""")
        page = parser.result()
        self.assertEqual(page["title"], "Topic evidence")
        self.assertEqual(page["description"], "A short description")
        self.assertIn("Primary evidence", page["content"])
        self.assertNotIn("Navigation noise", page["content"])
        self.assertNotIn("hidden()", page["content"])
        self.assertIn("https://example.org/source", page["links"])

    def test_fts_search_returns_source_and_primary_lens_filters(self):
        self.add("https://agency.gov/research", "agency.gov", "Evidence on search ranking", "BM25 and inverted index retrieval methods.", "likely_primary", "2024-01-01")
        self.add("https://blog.example/retrieval", "blog.example", "Ranking notes", "BM25 and inverted index retrieval methods.")
        standard = server.search_documents("BM25 inverted index", "standard")
        primary = server.search_documents("BM25 inverted index", "primary")
        self.assertEqual(standard["total"], 2)
        self.assertEqual(primary["total"], 1)
        self.assertEqual(primary["results"][0]["domain"], "agency.gov")
        self.assertIn("[[[BM25 ]]]", primary["results"][0]["excerpt"])
        self.assertTrue(primary["results"][0]["content_hash"])

    def test_update_replaces_fts_content(self):
        url = "https://example.org/article"
        self.add(url, "example.org", "Old title", "The old queryword appears here.")
        self.add(url, "example.org", "New title", "The updated evidenceword appears here.")
        self.assertEqual(server.search_documents("queryword")["total"], 0)
        result = server.search_documents("evidenceword")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["title"], "New title")

    def test_web_scope_follows_links_to_a_different_public_host(self):
        manager = server.CrawlManager()
        seed = "https://first.example/"
        external = "https://second.example/article"
        common = {
            "description": "Example description",
            "content": "This is enough extracted body text to pass the minimum crawler threshold.",
            "published": "",
            "source_type": "unknown",
        }
        pages = {
            seed: {**common, "url": seed, "domain": "first.example", "title": "First page", "content_hash": "first", "links": [external]},
            external: {**common, "url": external, "domain": "second.example", "title": "Second page", "content_hash": "second", "links": []},
        }
        saved = []
        manager._robots_allowed = lambda _url: True
        manager._extract = lambda url: pages[url]
        manager._save_page = lambda page: saved.append(page["url"])
        job_id = "test-web-crawl"
        manager.jobs[job_id] = {"id": job_id, "seed": seed, "host": "first.example", "scope": "web",
                                "max_pages": 2, "max_depth": 1, "status": "running", "visited": 0,
                                "indexed": 0, "skipped": 0, "sites": 0, "queued": 1, "current_url": "",
                                "errors": [], "started_at": server.utc_now(), "finished_at": None,
                                "_domains": set()}
        manager.active_hosts.add("first.example")
        manager._run(job_id, seed, "first.example", 2, "web", 1)
        self.assertEqual(saved, [seed, external])
        self.assertEqual(manager.jobs[job_id]["sites"], 2)
        self.assertEqual(manager.jobs[job_id]["status"], "completed")

    def test_blocks_private_network_urls(self):
        with self.assertRaises(ValueError):
            server.ensure_public_host("http://127.0.0.1/")
        with self.assertRaises(ValueError):
            server.ensure_public_host("http://localhost/")


if __name__ == "__main__":
    unittest.main()
