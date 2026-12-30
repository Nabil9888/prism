import json
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timezone
from pathlib import Path

import update_trending


class TrendingTests(unittest.TestCase):
    def test_split_words_handles_hashtags_and_camel_case(self):
        self.assertEqual(update_trending.split_words("#AIUpdates"), "AI Updates")
        self.assertEqual(update_trending.split_words("HelloWorld #Breaking_News"), "Hello World Breaking News")
        self.assertEqual(update_trending.split_words("  #OpenAI   launches  "), "Open AI launches")

    def test_clean_query_trims_stop_words_and_punctuation(self):
        self.assertEqual(
            update_trending.clean_query("The quick brown fox jumps over the lazy dog!!!"),
            "quick brown fox jumps",
        )
        self.assertEqual(update_trending.clean_query("#AIUpdates"), "AI Updates")
        self.assertEqual(update_trending.clean_query("Free giveaway click here"), "")
        self.assertEqual(update_trending.clean_query("!!!"), "")

    def test_parse_google_and_wikipedia_filter_noise(self):
        rss = ("<rss><channel><title>Trends</title>"
               "<item><title>Solar storm</title></item>"
               "<item><title>Election results</title></item></channel></rss>")
        self.assertEqual(update_trending.parse_google(rss), ["Solar storm", "Election results"])
        payload = {"items": [{"articles": [
            {"article": "Main_Page"},
            {"article": "Special:Search"},
            {"article": "Wikipedia:About"},
            {"article": "James_Webb_Space_Telescope"},
        ]}]}
        self.assertEqual(update_trending.parse_wikipedia(payload), ["James Webb Space Telescope"])

    def test_parse_newsapi_strips_source_suffix_and_noise(self):
        payload = {"articles": [
            {"title": "Solar storm hits Earth - NPR"},
            {"title": "[Removed]"},
            {"title": ""},
            {"title": None},
            {"title": "Election results | Reuters"},
        ]}
        self.assertEqual(update_trending.parse_newsapi(payload), ["Solar storm hits Earth", "Election results"])

    def test_parse_lemmy_and_spaceflight(self):
        self.assertEqual(
            update_trending.parse_lemmy({"posts": [{"post": {"name": "Climate summit talks"}}, {"post": {}}]}),
            ["Climate summit talks"],
        )
        self.assertEqual(
            update_trending.parse_spaceflight({"results": [{"title": "Mars rover landing"}, {"title": ""}]}),
            ["Mars rover landing"],
        )

    def test_index_matches_requires_every_key_word(self):
        index = {"vocabulary": {"photosynthesis", "solar", "storm", "telescope"}}
        self.assertTrue(update_trending.index_matches("Photosynthesis", index))
        self.assertTrue(update_trending.index_matches("Solar storms", index))
        self.assertFalse(update_trending.index_matches("Solar eclipse", index))
        self.assertFalse(update_trending.index_matches("Havana", index))
        self.assertFalse(update_trending.index_matches("Solar storm", None))

    def test_score_match_requires_strong_title_or_description_match(self):
        weights = {"harri": 2.0, "potter": 2.0}
        score, coverage = update_trending._score_match(
            weights, 4.0, {"harri", "potter"}, set(), set(), 0,
        )
        self.assertGreaterEqual(score, update_trending.MIN_TOPIC_SCORE)
        self.assertEqual(coverage, 1.0)

        weak = {"king": 3.0, "2026": 1.0, "film": 1.0}
        weak_score, weak_coverage = update_trending._score_match(
            weak, 5.0, set(), {"2026", "film"}, {"2026", "film"}, 0,
        )
        self.assertLess(weak_score, update_trending.MIN_TOPIC_SCORE)
        self.assertLess(weak_coverage, 1.0)

    def test_scored_selection_drops_weak_topics_and_same_result_duplicates(self):
        groups = {"x": ["Alpha topic", "Weak topic"], "wikipedia": ["Beta topic", "Alpha copy"]}
        index = {"vocabulary": {"alpha", "topic", "weak", "beta", "copy"}, "docs": []}
        scores = {
            "Alpha topic": (6.0, "https://example.org/alpha"),
            "Weak topic": (0.0, ""),
            "Beta topic": (5.5, "https://example.org/beta"),
            "Alpha copy": (7.0, "https://example.org/alpha"),
        }
        with unittest.mock.patch.object(update_trending, "_prepare_scoring", return_value={}), \
             unittest.mock.patch.object(update_trending, "score_topic",
                                       side_effect=lambda query, _index: scores[query]):
            topics = update_trending.select_topics(groups, mode="index-matched", index=index, limit=2)
        queries = [topic["query"] for topic in topics]
        self.assertIn("Beta topic", queries)
        self.assertEqual(sum(query in queries for query in ("Alpha topic", "Alpha copy")), 1)
        self.assertNotIn("Weak topic", queries)

    def test_select_topics_deduplicates_and_keeps_six(self):
        groups = {
            "x": ["#AIUpdates", "aiupdates", "Havana", "Free giveaway"],
            "google": ["Havana", "Solar storm", "Election results"],
            "bluesky": ["AI Updates", "Climate summit talks"],
            "mastodon": ["OpenSource", "Quantum leap"],
            "wikipedia": ["James Webb Space Telescope"],
        }
        topics = update_trending.select_topics(groups, mode="global", index=None, limit=6)
        self.assertEqual(len(topics), 6)
        queries = [topic["query"].lower() for topic in topics]
        self.assertEqual(len(queries), len(set(queries)))
        for topic in topics:
            self.assertEqual(set(topic), {"query", "label", "source"})
            self.assertIn(topic["source"], update_trending.SOURCES + ("index",))
        self.assertNotIn("free", " ".join(queries))

    def test_build_trending_schema_with_mocked_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            index_path = Path(tmp) / "prism-index.json"
            output_path = Path(tmp) / "trending.json"
            index_path.write_text(json.dumps({
                "docs": [
                    {"title": "Photosynthesis", "authority": 5.0},
                    {"title": "Machine learning", "authority": 4.0},
                ],
                "lexicon": {"photosynthesi": 1, "machin": 1, "learn": 1},
            }), encoding="utf-8")
            fetchers = {
                "x": lambda: ["#AIUpdates", "Havana"],
                "google": lambda: ["Solar storm"],
                "bluesky": lambda: ["Photosynthesis", "Climate summit talks"],
                "mastodon": lambda: ["Quantum leap"],
                "wikipedia": lambda: ["James Webb Space Telescope"],
            }
            now = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
            payload = update_trending.build_trending(
                geo="US", mode="hybrid", index_path=index_path, output=output_path,
                fetchers=fetchers, now=now,
            )
            saved = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(payload, saved)
        self.assertEqual(saved["date"], "2026-12-28")
        self.assertEqual(saved["updated_at"], "2026-12-28T00:00:00+00:00")
        self.assertTrue(5 <= len(saved["topics"]) <= 6)
        for topic in saved["topics"]:
            self.assertEqual(set(topic), {"query", "label", "source"})
            self.assertTrue(topic["query"])
            self.assertTrue(topic["label"])
            self.assertIn(topic["source"], update_trending.SOURCES + ("index",))
        # Hybrid mode puts index-matched trends first.
        self.assertEqual(saved["topics"][0]["query"], "Photosynthesis")
        self.assertEqual(saved["topics"][0]["source"], "bluesky")
        self.assertTrue(any(topic["source"] != "index" for topic in saved["topics"]))

    def test_all_sources_failing_falls_back_to_index_topics(self):
        with tempfile.TemporaryDirectory() as tmp:
            index_path = Path(tmp) / "prism-index.json"
            index_path.write_text(json.dumps({
                "docs": [
                    {"title": "Low page", "authority": 1.0},
                    {"title": "Top page", "authority": 9.0},
                    {"title": "Middle page", "authority": 5.0},
                ],
            }), encoding="utf-8")
            fetchers = {source: (lambda: (_ for _ in ()).throw(RuntimeError("offline")))
                        for source in update_trending.SOURCES}
            payload = update_trending.build_trending(
                mode="hybrid", index_path=index_path, fetchers=fetchers,
                now=datetime(2026, 12, 28, tzinfo=timezone.utc),
            )
        topics = payload["topics"]
        self.assertTrue(5 <= len(topics) <= 6)
        self.assertTrue(all(topic["source"] == "index" for topic in topics))
        queries = [topic["query"] for topic in topics]
        self.assertEqual(queries[:3], ["Top page", "Middle page", "Low page"])


class WorkerTrendingTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_worker_scheduled_builds_and_serves_trending(self):
        script = r"""
import worker from './worker/worker.js';
let stored = null;
const storeBinding = {
  idFromName: name => name,
  get: () => ({
    fetch: async (url, options) => {
      if (options && options.method === 'POST') {
        stored = JSON.parse(options.body);
        return new Response(JSON.stringify({saved: true}), {status: 200, headers: {'Content-Type': 'application/json'}});
      }
      return new Response(JSON.stringify(stored), {status: 200, headers: {'Content-Type': 'application/json'}});
    },
  }),
};
const headersSeen = {newsapiKey: '', calls: 0};
globalThis.fetch = async (url, options = {}) => {
  const target = String(url);
  const headers = options.headers || {};
  if (target.includes('newsapi.org')) {
    headersSeen.calls += 1;
    headersSeen.newsapiKey = headers['X-Api-Key'] || '';
  }
  if (target.includes('fxtwitter')) return new Response(JSON.stringify({trends: [{name: '#AIUpdates'}, {name: 'Free giveaway'}]}), {status: 200});
  if (target.includes('trends.google.com')) return new Response('<rss><channel><item><title>Solar storm</title></item></channel></rss>', {status: 200});
  if (target.includes('newsapi.org')) {
    if (!headersSeen.newsapiKey) return new Response('', {status: 401});
    return new Response(JSON.stringify({articles: [{title: 'Cuba strike talks - Reuters'}]}), {status: 200});
  }
  if (target.includes('bsky.app')) return new Response(JSON.stringify({topics: [{topic: 'Photosynthesis'}]}), {status: 200});
  if (target.includes('mastodon.social')) return new Response(JSON.stringify([{name: 'OpenSource'}]), {status: 200});
  if (target.includes('wikimedia.org')) return new Response(JSON.stringify({items: [{articles: [{article: 'Main_Page'}, {article: 'James_Webb_Space_Telescope'}]}]}), {status: 200});
  if (target.includes('hacker-news.firebaseio.com/v0/topstories.json')) return new Response(JSON.stringify([101]), {status: 200});
  if (target.includes('hacker-news.firebaseio.com/v0/item/101.json')) return new Response(JSON.stringify({title: 'Open source compiler'}), {status: 200});
  if (target.includes('lemmy.world')) return new Response(JSON.stringify({posts: [{post: {name: 'Climate summit talks'}}]}), {status: 200});
  if (target.includes('spaceflightnewsapi.net')) return new Response(JSON.stringify({results: [{title: 'Mars rover landing'}]}), {status: 200});
  return new Response('', {status: 404});
};
const env = {TRENDING_STORE: storeBinding, TRENDS_GEO: 'US', NEWSAPI_KEY: 'test-news-key'};
await worker.scheduled({}, env, null);
const response = await worker.fetch(new Request('https://prism-dict.arefin-nabil-988.workers.dev/api/trending', {headers: {Origin: 'https://nabil9888.github.io'}}), env);
const body = await response.json();
const options = await worker.fetch(new Request('https://prism-dict.arefin-nabil-988.workers.dev/api/trending', {method: 'OPTIONS'}), env);
const storedTopics = stored && stored.topics ? stored.topics.length : 0;
const callsWithKey = headersSeen.calls;
await worker.scheduled({}, {...env, NEWSAPI_KEY: '   '}, null);
process.stdout.write(JSON.stringify({
  status: response.status, body, optionsStatus: options.status,
  storedTopics,
  cors: response.headers.get('access-control-allow-origin'),
  newsapiCallsWithKey: callsWithKey, newsapiCallsWithoutKey: headersSeen.calls - callsWithKey,
}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], 200)
        self.assertEqual(payload["cors"], "https://nabil9888.github.io")
        body = payload["body"]
        self.assertEqual(body["date"], datetime.now(timezone.utc).date().isoformat())
        self.assertTrue(body["updated_at"].endswith("+00:00"))
        topics = body["topics"]
        self.assertTrue(5 <= len(topics) <= 18)
        self.assertEqual(payload["storedTopics"], len(topics))
        queries = [topic["query"].lower() for topic in topics]
        self.assertEqual(len(queries), len(set(queries)))
        self.assertNotIn("free", " ".join(queries))
        self.assertEqual(queries, [
            "ai updates", "solar storm", "cuba strike talks",
            "james webb space telescope", "open source compiler",
            "climate summit talks", "mars rover landing", "photosynthesis",
            "open source",
        ])
        for topic in topics:
            self.assertEqual(set(topic), {"query", "label", "source"})
            self.assertIn(topic["source"], update_trending.SOURCES + ("index",))
        self.assertEqual(payload["optionsStatus"], 204)
        self.assertEqual(payload["newsapiCallsWithKey"], 1)
        self.assertEqual(payload["newsapiCallsWithoutKey"], 0)


if __name__ == "__main__":
    unittest.main()
