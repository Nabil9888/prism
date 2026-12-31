import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import health_check

class HealthCheckTests(unittest.TestCase):
    def test_stale_trend_detection(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=40)).isoformat()
        def fake_fetch(url, timeout=10):
            if url.endswith("trending.json"):
                return 200, {}, ('{"topics":["a"],"updated_at":"%s"}' % old).encode()
            if url.endswith("index.html"):
                return 200, {}, b"<html></html>"
            if url.endswith("prism-index.json"):
                return 200, {}, b'{"doc_count":200,"term_count":1000,"docs":[],"postings":{}}'
            raise Exception("not found")
        health_check.fetch = fake_fetch
        results = health_check.check_site("https://example.com/", 36, 100)
        trend = [r for r in results if r[0] == "trending.json"][0]
        self.assertFalse(trend[1])

    def test_corrupt_index_detection(self):
        def fake_fetch(url, timeout=10):
            if url.endswith("prism-index.json"):
                return 200, {}, b"{bad json"
            if url.endswith("index.html"):
                return 200, {}, b"<html></html>"
            if url.endswith("trending.json"):
                return 200, {}, b'{"topics":["a"],"updated_at":"2026-01-01T00:00:00Z"}'
            raise Exception("not found")
        health_check.fetch = fake_fetch
        results = health_check.check_site("https://example.com/", 36, 100)
        idx = [r for r in results if r[0] == "prism-index.json"][0]
        self.assertFalse(idx[1])

    def test_worker_cors_timeout(self):
        def fake_fetch(url, timeout=10):
            raise TimeoutError("timeout")
        health_check.fetch = fake_fetch
        results = health_check.check_worker("https://worker.example.com", 5)
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0][1])

if __name__ == "__main__":
    unittest.main()