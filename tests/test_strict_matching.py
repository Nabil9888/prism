import json
import shutil
import subprocess
import unittest
from pathlib import Path

import indexer
import prism_engine

ROOT = Path(__file__).resolve().parent.parent


def make_page(url, title, description, text="", links=None):
    host = url.split("/")[2].replace("www.", "")
    return {"url": url, "domain": host, "title": title, "description": description, "text": text,
            "published": "", "fetched_at": "2026-12-19T00:00:00+00:00", "links": links or []}


class StrictMatchingTests(unittest.TestCase):
    def setUp(self):
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None
        prism_engine._vocab_cache["index"] = None
        prism_engine._vocab_cache["counts"] = None
        prism_engine._vocab_cache["trie"] = None

    def make_index(self, pages):
        return indexer.build_index(pages, built_at="2026-12-19T00:00:00+00:00")

    def base_pages(self):
        return [
            make_page("https://example.org/hi", "Hi — greeting",
                      "Hi is a friendly greeting used to say hello to people.",
                      text="Say hi when you meet people. Hi there!"),
            make_page("https://example.org/say", "Say hi to friends",
                      "This page says hi to friends and greets people.",
                      text="Say hi to your friends today."),
            make_page("https://example.org/his", "His story",
                      "This is his book about history.",
                      text="His high hopes and his family history."),
            make_page("https://example.org/high", "High mountain",
                      "A high peak with history.",
                      text="High altitude and his ambition."),
            make_page("https://example.org/buddhist", "Buddhist festival",
                      "Buddhist community and its history.",
                      text="Buddhist traditions and his teachings."),
            make_page("https://example.org/this", "This and that",
                      "This page discusses this topic.",
                      text="This is about this subject."),
            make_page("https://example.org/while", "While loop",
                      "While loops run while a condition holds.",
                      text="While condition is true, loop."),
            make_page("https://example.org/history", "History notes",
                      "History of the world.",
                      text="History matters."),
            make_page("https://example.org/friends", "Hi friends page",
                      "Hi friends, say hi to friends.",
                      text="Hi friends and hi friends again."),
        ]

    def test_hi_matches_only_whole_word_hi(self):
        index = self.make_index(self.base_pages())
        result = prism_engine.search("hi", 10, index=index)
        titles = {doc["title"] for doc in result["results"]}
        self.assertIn("Hi — greeting", titles)
        self.assertIn("Say hi to friends", titles)
        for bad in ("His story", "High mountain", "Buddhist festival",
                    "This and that", "While loop", "History notes"):
            self.assertNotIn(bad, titles)

    def test_hi_excludes_substring_containing_words(self):
        index = self.make_index(self.base_pages())
        result = prism_engine.search("hi", 10, index=index)
        titles = {doc["title"] for doc in result["results"]}
        self.assertNotIn("His story", titles)
        self.assertNotIn("High mountain", titles)
        self.assertNotIn("Buddhist festival", titles)

    def test_no_exact_whole_word_match_returns_empty(self):
        pages = [
            make_page("https://example.org/high", "High mountain",
                      "A high peak with history and his ambition.",
                      text="High altitude, his hopes, and history matter."),
        ]
        index = self.make_index(pages)
        self.assertEqual(prism_engine.search("hi", 5, index=index)["results"], [])
        self.assertEqual(prism_engine.search_index("hi", 5, index=index), [])

    def test_short_queries_do_not_fuzzy_or_prefix_expand(self):
        pages = [
            make_page("https://example.org/high", "High mountain",
                      "A high peak with history.",
                      text="High altitude and his ambition."),
        ]
        index = self.make_index(pages)
        postings = index["postings"]
        self.assertEqual(prism_engine.resolve_term(postings, "hi"), [])
        self.assertEqual(prism_engine.search("hi", 5, index=index)["results"], [])
        self.assertEqual(prism_engine.search("hii", 5, index=index)["results"], [])
        self.assertEqual(prism_engine.complete("hi"), [])

    def test_multi_word_requires_all_terms(self):
        index = self.make_index(self.base_pages())
        result = prism_engine.search("hi friends", 10, index=index)
        titles = {doc["title"] for doc in result["results"]}
        self.assertIn("Hi friends page", titles)
        self.assertNotIn("Hi — greeting", titles)

    def test_quoted_query_is_literal_whole_word(self):
        index = self.make_index(self.base_pages())
        result = prism_engine.search('"say hi"', 10, index=index)
        titles = {doc["title"] for doc in result["results"]}
        self.assertIn("Say hi to friends", titles)
        for bad in ("His story", "High mountain", "Buddhist festival"):
            self.assertNotIn(bad, titles)

    def test_no_unrelated_fallback_for_multi_word(self):
        index = self.make_index(self.base_pages())
        result = prism_engine.search("hi friends", 10, index=index)
        for doc in result["results"]:
            self.assertTrue(prism_engine.doc_contains_term(doc, "hi") or
                            prism_engine.doc_contains_term(doc, "friends"))

    def test_long_misspelled_word_suggests_not_blends(self):
        pages = [
            make_page("https://example.org/high", "High mountain",
                      "A high peak with history.",
                      text="High altitude and his ambition."),
        ]
        index = self.make_index(pages)
        result = prism_engine.search("zzzz", 5, index=index)
        self.assertEqual(result["results"], [])
        self.assertIsNone(result["suggestion"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_browser_fallback_strict_parity(self):
        pages = self.base_pages()
        index = self.make_index(pages)
        script = r"""
const fs = require('fs');
const vm = require('vm');
const indexJson = fs.readFileSync(0, 'utf8');
const context = {
  window: {},
  fetch: async url => {
    const value = String(url);
    if (value.includes('prism-index.json')) {
      return {ok: true, json: async () => JSON.parse(indexJson)};
    }
    if (value.includes('synonyms.json')) {
      return {ok: true, json: async () => ({groups: []})};
    }
    return {ok: false, json: async () => ({})};
  }
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('static-search.js', 'utf8'), context);
(async () => {
  const queries = ['hi', 'his', 'high', 'Buddhist', 'this', 'while', 'history', '"say hi"', 'hi friends'];
  const output = {};
  for (const query of queries) {
    const result = await context.window.prismStaticSearch(query, 10);
    output[query] = (result.results || []).map(doc => doc.title);
  }
  process.stdout.write(JSON.stringify(output));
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
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertIn("Hi — greeting", payload["hi"])
        self.assertIn("Say hi to friends", payload["hi"])
        for bad in ("His story", "High mountain", "Buddhist festival",
                    "This and that", "While loop", "History notes"):
            self.assertNotIn(bad, payload["hi"])
        self.assertIn("Say hi to friends", payload['"say hi"'])
        self.assertIn("Hi friends page", payload["hi friends"])

    def test_exact_url_query_ranks_that_page_first(self):
        pages = [
            make_page("https://community.example/", "Example home",
                      "Example home page. Read about the community, events and news for members.",
                      text="Welcome to the community. The community has events and news for every member."),
            make_page("https://community.example/community/", "Our Community",
                      "Community page with events, groups and news for example members.",
                      text="Find the community events, groups and news for example members."),
        ]
        index = self.make_index(pages)
        result = prism_engine.search("https://community.example/community/", 5, index=index)
        self.assertEqual(result["results"][0]["url"], "https://community.example/community/")
        # A normal word query still works.
        normal = prism_engine.search("community", 5, index=index)
        self.assertEqual({doc["url"] for doc in normal["results"]},
                         {"https://community.example/", "https://community.example/community/"})


if __name__ == "__main__":
    unittest.main()
