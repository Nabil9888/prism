import json
import shutil
import subprocess
import unicodedata
import unittest
from pathlib import Path

import bangla
import indexer
import prism_engine

ROOT = Path(__file__).resolve().parent.parent


def make_page(url, title, description, text=""):
    host = url.split("/")[2]
    return {"url": url, "domain": host, "title": title, "description": description,
            "text": text, "published": "", "fetched_at": "2026-12-31T00:00:00+00:00",
            "links": []}


class BanglaHelpersTests(unittest.TestCase):
    def test_unicode_normalization_nukta_zwj_and_punctuation(self):
        self.assertEqual(bangla.normalize_bangla("\u09dc"), bangla.normalize_bangla("\u09a1\u09bc"))
        self.assertEqual(bangla.normalize_bangla("\u09dd"), bangla.normalize_bangla("\u09a2\u09bc"))
        self.assertEqual(bangla.normalize_bangla("\u09df"), bangla.normalize_bangla("\u09af\u09bc"))
        self.assertEqual(bangla.normalize_bangla("মেয়ে"), bangla.normalize_bangla("\u09ae\u09c7\u09af\u09bc\u09c7"))
        self.assertTrue(unicodedata.is_normalized("NFC", bangla.normalize_bangla("মেয়ে")))
        self.assertEqual(bangla.normalize_bangla("বাংলা\u200cদেশ"), bangla.normalize_bangla("বাংলাদেশ"))
        self.assertEqual(bangla.normalize_bangla("ঢাকা\u200d"), bangla.normalize_bangla("ঢাকা"))
        self.assertEqual(prism_engine.words("ঢাকা। খবর"), ["ঢাকা", "খবর"])

    def test_bangla_stop_words_are_removed(self):
        for word in ("ও", "এবং", "কিন্তু", "এর", "থেকে", "জন্য"):
            self.assertIn(word, bangla.BANGLA_STOP_WORDS)
        a = prism_engine.parse_query("ঢাকা এবং খবর")
        b = prism_engine.parse_query("ঢাকা খবর")
        self.assertEqual(a["terms"], b["terms"])
        self.assertTrue(a["terms"])
        self.assertNotIn("এবং", a["terms"])

    def test_banglish_phonetic_variations_collapse(self):
        forms = ["bhalobasha", "valobasa", "bhalobasa"]
        self.assertEqual({bangla.banglish_phonetic(f) for f in forms}, {"valobasa"})
        self.assertEqual(bangla.banglish_phonetic("amaar"), "amar")
        self.assertEqual(bangla.banglish_phonetic("shikkha"), "sikha")
        self.assertEqual(bangla.banglish_phonetic("chhobi"), "cobi")
        self.assertEqual(bangla.banglish_phonetic("phul"), "ful")
        self.assertEqual(bangla.banglish_phonetic("mou"), "mu")
        self.assertEqual(bangla.banglish_phonetic("meen"), "min")
        self.assertEqual(bangla.banglish_phonetic("nei"), "ni")

    def test_bangla_to_banglish_transliteration(self):
        self.assertEqual(bangla.transliterate_bangla("ঢাকা"), "dhaka")
        self.assertEqual(bangla.banglish_phonetic(bangla.transliterate_bangla("খবর")), "khobor")
        self.assertEqual(bangla.banglish_phonetic(bangla.transliterate_bangla("ভালোবাসা")), "valobasa")
        self.assertEqual(bangla.banglish_phonetic(bangla.transliterate_bangla("শিক্ষা")), "sikha")
        self.assertEqual(bangla.banglish_phonetic(bangla.transliterate_bangla("বাংলা")), "bangla")


class BanglaSearchTests(unittest.TestCase):
    def setUp(self):
        self.pages = [
            make_page("https://bn.example/dhaka", "ঢাকা খবর",
                      "ঢাকা বাংলাদেশের রাজধানী। ঢাকা শহরের খবর ও তথ্য।",
                      "রাজধানী ঢাকার খবর এবং তথ্য এখানে পাওয়া যায়।"),
            make_page("https://banglish.example/dhaka", "Dhaka khobor",
                      "Dhaka shohorer khobor o tothyo. Rajdhani Dhaka khoborer tothyo.",
                      "Dhaka khobor bhalo kore poro."),
            make_page("https://en.example/dhaka", "Dhaka news",
                      "Dhaka is the capital city of Bangladesh and its news.",
                      "Latest news and updates from Dhaka."),
            make_page("https://bn.example/love", "ভালোবাসা",
                      "ভালোবাসা একটি সুন্দর অনুভূতি। মানুষ ভালোবাসা ভালোবাসে।",
                      "আমার ভালোবাসা ও ভালোবাসার গল্প।"),
            make_page("https://banglish.example/love", "Valobasa",
                      "Valobasa ekta sundor onuvuti. Manush valobasa valobase.",
                      "Amar valobasa o bhalobasar golpo."),
            make_page("https://bn.example/girl", "মেয়ে",
                      "একটি মেয়ে ছবি আঁকে এবং গান গায়।",
                      "মেয়েটি স্কুলে যায় এবং লেখাপড়া করে।"),
        ]
        self.index = indexer.build_index(self.pages, built_at="2026-12-31T00:00:00+00:00")

    def test_dual_index_stores_bangla_and_phonetic_banglish(self):
        self.assertEqual(self.index["version"], 5)
        postings = self.index["postings"]
        for key in ("ঢাকা", "dhaka", "খবর", "khobor", "ভালোবাসা", "valobasa"):
            self.assertIn(key, postings)
        doc = self.index["docs"][0]
        self.assertIn("ঢাকা খবর", doc["bangla"])
        self.assertIn("dhaka khobor", doc["banglish"])

    def test_bangla_to_bangla_query_with_normalization_and_stop_words(self):
        result = prism_engine.search("ঢাকা খবর", 10, index=self.index)
        self.assertEqual(result["results"][0]["title"], "ঢাকা খবর")
        # Danda, ZWNJ and stop words do not change the match.
        noisy = prism_engine.search("ঢাকা\u200c। এবং খবর", 10, index=self.index)
        self.assertEqual(noisy["results"][0]["title"], "ঢাকা খবর")
        # Precomposed and decomposed nukta spellings find the same page.
        for spelling in ("মেয়ে", "\u09ae\u09c7\u09af\u09bc\u09c7"):
            titles = [doc["title"] for doc in prism_engine.search(spelling, 10, index=self.index)["results"]]
            self.assertIn("মেয়ে", titles)

    def test_banglish_to_banglish_and_phonetic_variations(self):
        result = prism_engine.search("dhaka khobor", 10, index=self.index)
        self.assertEqual(result["results"][0]["title"], "Dhaka khobor")
        for spelling in ("bhalobasha", "valobasa", "bhalobasa"):
            titles = [doc["title"] for doc in prism_engine.search(spelling, 10, index=self.index)["results"]]
            self.assertIn("ভালোবাসা", titles)

    def test_cross_script_queries_match_both_ways(self):
        # Banglish query -> Bangla page.
        banglish = prism_engine.search("dhaka khobor", 10, index=self.index)
        self.assertIn("ঢাকা খবর", [doc["title"] for doc in banglish["results"]])
        # Bangla query -> Banglish page.
        bangla_query = prism_engine.search("ঢাকা খবর", 10, index=self.index)
        self.assertIn("Dhaka khobor", [doc["title"] for doc in bangla_query["results"]])
        # Banglish query -> Bangla page with different Roman spelling.
        love = prism_engine.search("bhalobasha", 10, index=self.index)
        self.assertIn("ভালোবাসা", [doc["title"] for doc in love["results"]])

    def test_exact_match_ranks_above_phonetic_match(self):
        bangla_query = prism_engine.search("ঢাকা খবর", 10, index=self.index)
        titles = [doc["title"] for doc in bangla_query["results"]]
        self.assertEqual(titles[0], "ঢাকা খবর")
        self.assertLess(titles.index("ঢাকা খবর"), titles.index("Dhaka khobor"))
        banglish_query = prism_engine.search("dhaka khobor", 10, index=self.index)
        titles = [doc["title"] for doc in banglish_query["results"]]
        self.assertEqual(titles[0], "Dhaka khobor")
        self.assertLess(titles.index("Dhaka khobor"), titles.index("ঢাকা খবর"))
        love = [doc["title"] for doc in prism_engine.search("ভালোবাসা", 10, index=self.index)["results"]]
        self.assertEqual(love[0], "ভালোবাসা")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_browser_fallback_cross_script_parity(self):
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
  const queries = ['ঢাকা খবর', 'dhaka khobor', 'bhalobasha', 'ঢাকা\u200c। এবং খবর'];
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
            input=json.dumps(self.index, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["ঢাকা খবর"][0], "ঢাকা খবর")
        self.assertIn("Dhaka khobor", payload["ঢাকা খবর"])
        self.assertEqual(payload["dhaka khobor"][0], "Dhaka khobor")
        self.assertIn("ঢাকা খবর", payload["dhaka khobor"])
        self.assertIn("ভালোবাসা", payload["bhalobasha"])
        self.assertEqual(payload["ঢাকা\u200c। এবং খবর"][0], "ঢাকা খবর")


if __name__ == "__main__":
    unittest.main()
