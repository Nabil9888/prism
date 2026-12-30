import json
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
