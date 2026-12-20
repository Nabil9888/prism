import gzip
import re
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import crawler


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        server.requests.append((self.path, self.headers.get("If-None-Match"), self.headers.get("If-Modified-Since")))
        route = server.routes.get(self.path)
        if route is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        status, headers, body = route(self) if callable(route) else route
        if status is None:
            return
        etag = headers.get("ETag")
        if etag and self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def html_page(title, text, links=(), head=""):
    anchors = "".join(f'<a href="{href}">{href}</a> ' for href in links)
    return (f"<html><head><title>{title}</title>{head}</head><body><main>"
            f"<p>{text}</p><p>{anchors}</p></main></body></html>")


def text_bytes(page, content_type="text/html; charset=utf-8"):
    return (200, {"Content-Type": content_type}, page.encode("utf-8"))


class CrawlerTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.routes = {}
        self.server.requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def route(self, path, page, headers=None, status=200):
        body_headers = {"Content-Type": "text/html; charset=utf-8"}
        body_headers.update(headers or {})
        self.server.routes[path] = (status, body_headers, page.encode("utf-8") if isinstance(page, str) else page)

    def requested_paths(self):
        return [path for path, _, _ in self.server.requests]

    def test_parse_sitemap_urlset_index_and_gzip_fetch(self):
        urlset = """<?xml version="1.0"?><urlSet xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>{}/alpha</loc></url><url><loc>{}/beta?utm_source=x</loc></url><url><loc>mailto:x@y.z</loc></url>
        </urlSet>""".format(self.base, self.base)
        urls, children = crawler.parse_sitemap(urlset, limit=10)
        self.assertEqual(urls, [f"{self.base}/alpha", f"{self.base}/beta"])
        self.assertEqual(children, [])
        index = f"""<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <sitemap><loc>{self.base}/sitemap-a.xml.gz</loc></sitemap>
            <sitemap><loc>{self.base}/sitemap-b.xml</loc></sitemap></sitemapindex>"""
        urls, children = crawler.parse_sitemap(index, limit=1)
        self.assertEqual(urls, [])
        self.assertEqual(children, [f"{self.base}/sitemap-a.xml.gz", f"{self.base}/sitemap-b.xml"])
        self.assertEqual(crawler.page_parser.canonicalize_url("https://en.wikipedia.org/wiki/C%2B%2B"),
                         "https://en.wikipedia.org/wiki/C++")
        self.assertEqual(crawler.page_parser.canonicalize_url("https://en.wikipedia.org/wiki/Newton%27s_laws"),
                         "https://en.wikipedia.org/wiki/Newton's_laws")
        self.assertEqual(crawler.page_parser.canonicalize_url("https://en.wikipedia.org/wiki/Pok%C3%A9mon"),
                         "https://en.wikipedia.org/wiki/Pok%C3%A9mon")
        self.assertEqual(crawler.parse_sitemap("not xml at all"), ([], []))
        gz = gzip.compress(f"<urlset><url><loc>{self.base}/from-gz</loc></url></urlset>".encode("utf-8"))
        self.server.routes["/sitemap.xml.gz"] = (200, {"Content-Type": "application/gzip"}, gz)
        self.assertIn(f"{self.base}/from-gz", crawler.fetch_sitemap(f"{self.base}/sitemap.xml.gz"))

    def test_fetch_html_decodes_gzip_and_rejects_non_html(self):
        page = html_page("Gzip page", "This gzipped page explains how compressed responses are decoded by the crawler.")
        compressed = gzip.compress(page.encode("utf-8"))
        self.server.routes["/gzip"] = (200, {"Content-Type": "text/html; charset=utf-8", "Content-Encoding": "gzip"}, compressed)
        result = crawler.fetch_html(f"{self.base}/gzip")
        self.assertIn("Gzip page", result.text)
        self.assertNotIn("\ufffd", result.text)
        self.server.routes["/image.png"] = (200, {"Content-Type": "image/png"}, b"\x89PNG\r\n")
        with self.assertRaises(crawler.FetchError) as ctx:
            crawler.fetch_html(f"{self.base}/image.png")
        self.assertIn("not HTML", ctx.exception.reason)
        with self.assertRaises(crawler.FetchError) as ctx:
            crawler.fetch_html(f"{self.base}/missing")
        self.assertEqual(ctx.exception.status, 404)

    def test_crawl_uses_robots_nofollow_dedupe_and_sitemaps(self):
        root_text = "Root page about the Prism crawler and its polite URL frontier for search indexing."
        self.route("/robots.txt",
                   f"User-agent: *\nDisallow: /private/\nSitemap: {self.base}/sitemap.xml\n",
                   {"Content-Type": "text/plain"})
        self.route("/", html_page("Root page", root_text,
                                  links=["/a", "/a?utm_source=feed", "/private/secret", "/dup", "/nofollow",
                                         "/noindex", "/redirect", "/image.png"]))
        alpha = ("Alpha page", "Alpha content covers link discovery, canonical URLs and crawl priorities in detail.")
        self.route("/a", html_page(*alpha))
        self.route("/dup", html_page("Almost alpha", alpha[1]))
        self.route("/nofollow", html_page("Nofollow page",
                                          "This page asks crawlers not to follow its links to hidden pages at all.",
                                          links=["/hidden"], head='<meta name="robots" content="nofollow">'))
        self.route("/noindex", html_page("Noindex page",
                                         "This page has a noindex header but links to a normal page that should be kept.",
                                         links=["/noindex-linked"]),
                   {"X-Robots-Tag": "noindex"})
        self.route("/noindex-linked", html_page("Linked from noindex",
                                                "This normal page was discovered through a link on a noindex page."))
        self.route("/redirect", "", {"Location": "/final", "Content-Type": "text/html"}, status=302)
        self.route("/final", html_page("Final page",
                                       "The final page sits behind one redirect and explains canonical target URLs."))
        self.server.routes["/private/secret"] = (200, {"Content-Type": "text/html"}, html_page("Secret", "secret " * 40).encode())
        self.server.routes["/hidden"] = (200, {"Content-Type": "text/html"}, html_page("Hidden", "hidden " * 40).encode())
        self.server.routes["/image.png"] = (200, {"Content-Type": "image/png"}, b"\x89PNG")
        self.route("/sitemap.xml", f"""<urlset><url><loc>{self.base}/from-sitemap</loc></url></urlset>""",
                   {"Content-Type": "application/xml"})
        self.route("/from-sitemap", html_page("From sitemap", "This page was found only through the XML sitemap file that robots.txt listed for the crawler to read."))

        result = crawler.crawl([f"{self.base}/"], depth=3, max_pages=50, workers=2, delay=0.0, max_links=20,
                               sitemaps=True, max_sitemap_urls=10, log=lambda *a: None)
        titles = {page["title"] for page in result["pages"]}
        urls = [page["url"] for page in result["pages"]]
        stats = result["stats"]
        self.assertIn("Root page", titles)
        self.assertIn("Alpha page", titles)
        self.assertIn("Final page", titles)
        self.assertIn("Nofollow page", titles)
        self.assertIn("Linked from noindex", titles)
        self.assertIn("From sitemap", titles)
        self.assertNotIn("Noindex page", titles)
        self.assertNotIn("Almost alpha", titles)
        self.assertIn("/noindex", self.requested_paths())
        self.assertIn(f"{self.base}/final", urls)
        self.assertNotIn(f"{self.base}/redirect", urls)
        self.assertNotIn(f"{self.base}/dup", urls)
        self.assertGreaterEqual(stats["robots_blocked"], 1)
        self.assertGreaterEqual(stats["redirects"], 1)
        self.assertGreaterEqual(stats["duplicates"], 1)
        self.assertGreaterEqual(stats["noindex"], 1)
        self.assertEqual(stats["sitemap_urls"], 1)
        self.assertEqual(stats["sitemap_queued"], 1)
        self.assertNotIn("/private/secret", self.requested_paths())
        self.assertNotIn("/hidden", self.requested_paths())
        self.assertNotIn("/image.png", self.requested_paths())
        self.assertNotIn("/a?utm_source=feed", self.requested_paths())
        self.assertEqual(stats["crawled"], len(result["pages"]))
        self.assertTrue(any("blocked by robots.txt" in failure["reason"] for failure in result["failures"]))
        stored = next(page for page in result["pages"] if page["url"] == f"{self.base}/a")
        self.assertNotIn("robots", stored)
        self.assertIn("links", stored)

    def test_incremental_crawl_sends_validators_and_reuses_fresh_pages(self):
        self.route("/robots.txt", "User-agent: *\nAllow: /\n", {"Content-Type": "text/plain"})
        self.route("/", html_page("Root incremental", "Root text for the incremental crawl test has enough words to be parsed as a useful page.",
                                  links=["/child"]), {"ETag": '"root-v1"'})
        self.route("/child", html_page("Child incremental", "Child text for the incremental crawl test has enough words to be parsed as a useful page."),
                   {"ETag": '"child-v1"'})
        first = crawler.crawl([f"{self.base}/"], depth=1, max_pages=10, workers=1, delay=0.0, log=lambda *a: None)
        self.assertEqual({page["title"] for page in first["pages"]}, {"Root incremental", "Child incremental"})
        root = next(page for page in first["pages"] if page["url"] == f"{self.base}/")
        self.assertEqual(root["etag"], '"root-v1"')
        self.assertEqual(len(self.server.requests), 3)  # robots.txt + root + child

        self.server.requests.clear()
        second = crawler.crawl([f"{self.base}/"], depth=1, max_pages=10, workers=1, delay=0.0,
                               previous=first["pages"], recrawl_after_hours=0, log=lambda *a: None)
        self.assertEqual(second["stats"]["not_modified"], 2)
        self.assertEqual(second["stats"]["crawled"], 2)
        conditional = [(path, etag) for path, etag, _ in self.server.requests if path in ("/", "/child")]
        self.assertEqual(sorted(conditional), [("/", '"root-v1"'), ("/child", '"child-v1"')])
        self.assertEqual({page["title"] for page in second["pages"]}, {"Root incremental", "Child incremental"})

        self.server.requests.clear()
        third = crawler.crawl([f"{self.base}/"], depth=1, max_pages=10, workers=1, delay=0.0,
                              previous=first["pages"], recrawl_after_hours=24, log=lambda *a: None)
        self.assertGreaterEqual(third["stats"]["reused"], 2)
        self.assertEqual([path for path in self.requested_paths() if path != "/robots.txt"], [])
        self.assertEqual({page["title"] for page in third["pages"]}, {"Root incremental", "Child incremental"})

    def test_near_duplicate_filter(self):
        deduper = crawler.NearDuplicateFilter()
        text = ("The Prism crawler removes boilerplate, follows links politely and stores readable text "
                "for the search index. It also checks robots rules before every request. " * 4).strip()
        self.assertTrue(deduper.add(text, "https://a.example/one"))
        self.assertFalse(deduper.add(text, "https://a.example/two"))
        self.assertFalse(deduper.add(text + " Extra words at the end.", "https://a.example/three"))
        self.assertTrue(deduper.add("Completely different text about photosynthesis in plants and algae.", "https://a.example/four"))
        self.assertTrue(deduper.fingerprint(text) != deduper.fingerprint("another text"))

    def test_frontier_priority_stop_and_link_priority(self):
        frontier = crawler.URLFrontier(max_pages=3)
        self.assertTrue(frontier.push("https://a.example/a?x=1", 0, 5))
        self.assertTrue(frontier.push("https://a.example/b", 0, 1))
        self.assertTrue(frontier.push("https://a.example/c", 1, 1))
        self.assertFalse(frontier.push("https://a.example/d", 0, 0))
        self.assertEqual(frontier.pop(), (0, "https://a.example/b"))
        frontier.done()
        frontier.stop()
        self.assertIsNone(frontier.pop())
        self.assertFalse(frontier.push("https://a.example/e", 0, 0))
        clean = crawler.link_priority("https://a.example/article")
        self.assertLess(clean, crawler.link_priority("https://a.example/article?ref=home"))
        self.assertLess(clean, crawler.link_priority("https://a.example/a/b/c/d"))
        self.assertLess(clean, crawler.link_priority("https://a.example/login"))


if __name__ == "__main__":
    unittest.main()
