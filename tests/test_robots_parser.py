import contextlib
import io
import unittest

import discover_seeds
from robots_parser import RobotsRules


UA = "PrismSeedDiscovery/1.0 (https://github.com/Nabil9888/prism; seed worker)"


class RobotsParserTests(unittest.TestCase):
    def test_longest_match_wins_allow_over_disallow(self):
        rules = RobotsRules.parse(
            "User-agent: *\nDisallow: /docs/\nAllow: /docs/public/\n"
        )
        self.assertTrue(rules.allowed(UA, "https://example.com/docs/public/guide"))
        decision = rules.check(UA, "https://example.com/docs/private")
        self.assertFalse(decision.allowed)
        self.assertIn("Disallow: /docs/", decision.rule)
        self.assertIn("line 2", decision.rule)

    def test_allow_wins_on_equal_length(self):
        rules = RobotsRules.parse("User-agent: *\nDisallow: /page\nAllow: /page\n")
        self.assertTrue(rules.allowed(UA, "https://example.com/page"))

    def test_wildcards_and_end_anchor(self):
        rules = RobotsRules.parse(
            "User-agent: *\nDisallow: /*.pdf$\nDisallow: /private*\n"
        )
        self.assertFalse(rules.allowed(UA, "https://example.com/report.pdf"))
        self.assertTrue(rules.allowed(UA, "https://example.com/report.pdf?download=1"))
        self.assertFalse(rules.allowed(UA, "https://example.com/private/area"))
        self.assertTrue(rules.allowed(UA, "https://example.com/public/area"))

    def test_query_string_is_part_of_the_match(self):
        rules = RobotsRules.parse("User-agent: *\nDisallow: /*?sort=\n")
        self.assertFalse(rules.allowed(UA, "https://example.com/list?sort=name"))
        self.assertTrue(rules.allowed(UA, "https://example.com/list"))

    def test_specific_user_agent_overrides_wildcard(self):
        rules = RobotsRules.parse(
            "User-agent: *\nDisallow: /\n\n"
            "User-agent: PrismSeedDiscovery\nAllow: /docs/\nDisallow: /docs/private/\n"
        )
        self.assertTrue(rules.allowed(UA, "https://example.com/docs/public"))
        self.assertFalse(rules.allowed(UA, "https://example.com/docs/private/x"))
        self.assertTrue(rules.allowed(UA, "https://example.com/other"))

    def test_matching_groups_are_merged_and_case_insensitive(self):
        rules = RobotsRules.parse(
            "User-agent: prismseed\nDisallow: /a/\n\n"
            "User-agent: other\nDisallow: /\n\n"
            "User-agent: PrismSeedDiscovery\nDisallow: /b/\n"
        )
        self.assertFalse(rules.allowed(UA, "https://example.com/a/x"))
        self.assertFalse(rules.allowed(UA, "https://example.com/b/x"))
        self.assertTrue(rules.allowed(UA, "https://example.com/c"))

    def test_empty_disallow_and_malformed_lines(self):
        rules = RobotsRules.parse(
            "\ufeff# comment\r\nDisallow: /before-agent\r\n"
            "User-agent: *\r\nDisallow:\r\nbad line\r\nAllow: relative\r\n"
            "Disallow: /secret # trailing comment\r\n"
        )
        self.assertTrue(rules.allowed(UA, "https://example.com/anything"))
        self.assertTrue(rules.allowed(UA, "https://example.com/before-agent"))
        self.assertFalse(rules.allowed(UA, "https://example.com/secret/page"))

    def test_sitemaps_are_collected(self):
        rules = RobotsRules.parse(
            "Sitemap: https://example.com/sitemap.xml\n"
            "User-agent: *\nDisallow: /private/\n"
        )
        self.assertEqual(rules.sitemaps, ["https://example.com/sitemap.xml"])

    def test_percent_encoding_normalization(self):
        rules = RobotsRules.parse("User-agent: *\nDisallow: /caf%c3%a9/\n")
        self.assertFalse(rules.allowed(UA, "https://example.com/caf%C3%A9/menu"))


class FetcherRobotsTests(unittest.TestCase):
    def make_fetcher(self, response, trusted_domains=""):
        fetcher = discover_seeds.Fetcher(delay=0, timeout=1, trusted_domains=trusted_domains)
        calls = []

        def fake_get(url, accept):
            calls.append(url)
            if isinstance(response, Exception):
                raise response
            return response

        fetcher._get = fake_get
        return fetcher, calls

    def test_404_allows_all(self):
        fetcher, _ = self.make_fetcher({"url": "https://example.com/robots.txt", "status": 404, "content_type": "", "text": ""})
        self.assertTrue(fetcher.allowed("https://example.com/page"))

    def test_5xx_and_network_error_fail_safe(self):
        for response, text in (
            ({"url": "https://example.com/robots.txt", "status": 503, "content_type": "", "text": ""}, "HTTP 503"),
            (None, "unreachable"),
        ):
            fetcher, _ = self.make_fetcher(response)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertFalse(fetcher.allowed("https://example.com/page"))
            self.assertIn(text, stderr.getvalue())

    def test_403_denies_all(self):
        fetcher, _ = self.make_fetcher({"url": "https://example.com/robots.txt", "status": 403, "content_type": "", "text": ""})
        self.assertFalse(fetcher.allowed("https://example.com/page"))

    def test_rejection_logs_exact_rule(self):
        robots = "User-agent: *\nDisallow: /private/\nAllow: /private/open/\n"
        fetcher, _ = self.make_fetcher({"url": "https://example.com/robots.txt", "status": 200, "content_type": "text/plain", "text": robots})
        self.assertTrue(fetcher.allowed("https://example.com/private/open/page"))
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertFalse(fetcher.allowed("https://example.com/private/other"))
        log = stderr.getvalue()
        self.assertIn("https://example.com/private/other", log)
        self.assertIn("Disallow: /private/ (line 2, user-agent: *)", log)

    def test_trusted_domains_skip_robots_check(self):
        fetcher, calls = self.make_fetcher(
            AssertionError("robots.txt must not be fetched for trusted hosts"),
            trusted_domains="staging.local, http://localhost:8000",
        )
        self.assertTrue(fetcher.allowed("http://staging.local/page"))
        self.assertTrue(fetcher.allowed("http://localhost:8000/page"))
        self.assertEqual(calls, [])

    def test_get_returns_none_for_non_success_status(self):
        fetcher, _ = self.make_fetcher(
            {"url": "https://example.com/page", "status": 404, "content_type": "text/html", "text": "not found"}
        )
        self.assertIsNone(fetcher.get("https://example.com/page"))

    def test_sitemaps_come_from_parsed_robots(self):
        robots = "Sitemap: https://example.com/sitemap.xml\nUser-agent: *\nDisallow: /private/\n"
        fetcher, _ = self.make_fetcher({"url": "https://example.com/robots.txt", "status": 200, "content_type": "text/plain", "text": robots})
        self.assertEqual(fetcher.sitemaps_for("https://example.com/page"), ["https://example.com/sitemap.xml"])


if __name__ == "__main__":
    unittest.main()
