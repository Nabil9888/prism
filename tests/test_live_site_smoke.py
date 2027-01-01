import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class LiveSiteSmokeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_live_site_happy_path_shows_ai_overview(self):
        # Build a small Prism index so the static path has results to attach to.
        import sys
        sys.path.insert(0, str(ROOT))
        import indexer
        pages = [
            {
                "url": "https://example.org/yemen",
                "domain": "example.org",
                "title": "Yemen conflict overview",
                "description": "Background on the conflict in Yemen.",
                "text": "Fighting in Yemen continues with strikes and talks.",
                "published": "",
                "fetched_at": "2026-12-19T00:00:00+00:00",
                "links": [],
            }
        ]
        index = indexer.build_index(pages, built_at="2026-12-19T00:00:00+00:00")

        overview = {
            "query": "usa yemen war",
            "summary": "Fighting between the US and Houthi forces in Yemen continues. [1]",
            "sections": [
                {"type": "bullets", "items": ["Strikes hit Sanaa and other cities. [1][2]", "Talks remain stalled. [2]"]},
            ],
            "sources": [
                {"id": 1, "marker": "[1]", "title": "Reuters Yemen", "url": "https://reuters.com/yemen", "domain": "reuters.com", "snippet": "Yemen war news."},
                {"id": 2, "marker": "[2]", "title": "Wikipedia Yemen", "url": "https://en.wikipedia.org/wiki/Yemen", "domain": "en.wikipedia.org", "snippet": "Yemen is a country."},
            ],
            "citations": None,
            "grounded": True,
            "answer": None,
            "note": "AI Overview built from the cited sources.",
        }
        overview["citations"] = overview["sources"]
        overview["answer"] = {
            "kind": "ai_overview",
            "label": "AI Overview",
            "text": overview["summary"],
            "summary": overview["summary"],
            "sections": overview["sections"],
            "sources": overview["sources"],
            "citations": overview["sources"],
            "note": overview["note"],
        }

        script = r"""
const fs = require('fs');
const vm = require('vm');
const indexJson = fs.readFileSync(0, 'utf8');
const overview = JSON.parse(process.env.OVERVIEW_JSON);
const context = {
  window: {},
  fetch: async url => {
    url = String(url);
    if (url.includes('prism-index.json')) return {ok: true, status: 200, json: async () => JSON.parse(indexJson)};
    if (url.includes('/api/overview')) return {ok: true, status: 200, json: async () => ({overview})};
    throw new Error('unexpected fetch: ' + url);
  }
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('static-search.js', 'utf8'), context);
(async () => {
  const result = await context.window.prismStaticSearch('usa yemen war', 5);
  process.stdout.write(JSON.stringify(result));
})().catch(error => { console.error(error && error.stack || error); process.exit(1); });
"""
        completed = subprocess.run(
            ["node", "-e", script],
            cwd=str(ROOT),
            input=json.dumps(index),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            env={**os.environ, "OVERVIEW_JSON": json.dumps(overview)},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)

        # AI Overview card data is present.
        self.assertTrue(result.get("ai_overview"), "expected ai_overview on the live site path")
        ai = result["ai_overview"]
        self.assertTrue(ai.get("summary"), "AI Overview summary missing")
        self.assertIn("[1]", ai["summary"], "citation marker missing from summary")
        sources = ai.get("sources") or []
        self.assertGreaterEqual(len(sources), 1, "AI Overview sources missing")
        for src in sources:
            self.assertIn("id", src)
            self.assertTrue(src.get("url"), "source url missing")
        # app.js renders the card from result.answer when kind is ai_overview.
        self.assertIsNotNone(result.get("answer"), "answer missing")
        self.assertEqual(result["answer"].get("kind"), "ai_overview")
        self.assertIn("[1]", result["answer"].get("text", ""), "citation marker missing from answer text")

        # UI wiring: page contains the AI Overview card, sources container, and the
        # "Chat about this answer" follow-up form; app.js unhides the form and
        # renders citation badges when an AI Overview appears.
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="answer-card"', html)
        self.assertIn('id="answer-sources"', html)
        self.assertIn('overview-followup', html)
        self.assertIn("Chat about this answer", html)
        app_js = (ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("followup.hidden = false", app_js)
        self.assertIn("citation-badge", app_js)


if __name__ == "__main__":
    unittest.main()
