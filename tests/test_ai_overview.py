import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_overview
import server


def fake_gemini(fanout, synthesis, followup=None):
    """Return a Gemini stand-in that picks its reply by prompt text."""
    def call(prompt, model):
        if "query planner" in prompt:
            return json.dumps(fanout)
        if "Follow-up question" in prompt:
            return json.dumps(followup or {"answer": "Follow-up answer. [1]", "used_source_ids": [1]})
        return json.dumps(synthesis)
    return call


SYNTHESIS = {
    "summary": "Fighting between the US and Houthi forces in Yemen continues. [1]",
    "bullets": ["Strikes hit Sanaa and other cities. [1][2]", "Talks remain stalled. [2]"],
    "table": None,
}


class IntentTests(unittest.TestCase):
    def test_question_comparison_and_informational_queries_trigger(self):
        self.assertTrue(ai_overview.detect_intent("what is the capital of France", 10)["trigger"])
        self.assertTrue(ai_overview.detect_intent("python vs java", 10)["trigger"])
        self.assertEqual(ai_overview.detect_intent("python vs java", 10)["intent"], "comparison")
        self.assertTrue(ai_overview.detect_intent("usa yemen war", 0)["trigger"])
        self.assertEqual(ai_overview.detect_intent("usa yemen war", 0)["intent"], "informational")

    def test_every_non_empty_query_triggers(self):
        self.assertTrue(ai_overview.detect_intent("example.com", 0)["trigger"])
        self.assertEqual(ai_overview.detect_intent("example.com", 0)["intent"], "navigational")
        self.assertTrue(ai_overview.detect_intent("site:wikipedia.org python", 0)["trigger"])
        self.assertTrue(ai_overview.detect_intent("photosynthesis", 3)["trigger"])
        self.assertFalse(ai_overview.detect_intent("", 0)["trigger"])
        with patch.dict(os.environ, {"AI_OVERVIEW_ENABLED": "0"}, clear=False):
            self.assertFalse(ai_overview.detect_intent("usa yemen war", 0)["trigger"])

    def test_lookup_with_no_local_results_triggers(self):
        result = ai_overview.detect_intent("photosynthesis", 0)
        self.assertTrue(result["trigger"])
        self.assertEqual(result["intent"], "lookup")


class FanOutTests(unittest.TestCase):
    def test_parse_subqueries_reads_json_and_dedupes(self):
        text = 'Here: ```json\n["usa yemen war timeline", "usa yemen war timeline", "houthi strikes", "ceasefire talks", "un response", "extra"]\n```'
        parsed = ai_overview.parse_subqueries(text)
        self.assertEqual(parsed, ["usa yemen war timeline", "houthi strikes", "ceasefire talks", "un response", "extra"])

    def test_fan_out_uses_model_reply_and_pads_with_heuristics(self):
        reply = fake_gemini(["q1", "q2"], SYNTHESIS)
        queries = ai_overview.fan_out_subqueries("usa yemen war", {"intent": "informational"}, reply)
        self.assertGreaterEqual(len(queries), 3)
        self.assertEqual(queries[:2], ["q1", "q2"])
        self.assertTrue(any("usa yemen war" in item for item in queries))

    def test_fan_out_falls_back_when_model_fails(self):
        def broken(prompt, model):
            raise RuntimeError("quota")
        queries = ai_overview.fan_out_subqueries("usa yemen war", {"intent": "informational"}, broken)
        self.assertGreaterEqual(len(queries), 3)
        self.assertLessEqual(len(queries), 5)
        self.assertIn("usa yemen war", queries)


class RetrievalTests(unittest.TestCase):
    def test_normalize_url_drops_tracking_and_fragments(self):
        self.assertEqual(
            ai_overview.normalize_url("HTTPS://Example.org/a/?utm_source=x&b=2#frag"),
            "https://example.org/a/?b=2",
        )
        self.assertEqual(ai_overview.normalize_url("ftp://example.org/file"), "")

    def test_chunk_passages_splits_long_text(self):
        text = " ".join(f"Sentence number {i} has words in it." for i in range(60))
        chunks = ai_overview.chunk_passages(text, max_chars=120, max_chunks=2)
        self.assertLessEqual(len(chunks), 2)
        self.assertTrue(chunks)
        self.assertTrue(all(len(chunk) <= 120 for chunk in chunks))

    def test_rank_sources_dedupes_scores_authority_and_numbers(self):
        candidates = [
            {"url": "https://www.reuters.com/world/yemen?utm_source=x", "title": "Reuters Yemen",
             "domain": "reuters.com", "snippet": "Yemen war news.", "provider": "Gemini Search",
             "subquery": "usa yemen war", "passages": ["Yemen war update."]},
            {"url": "https://reuters.com/world/yemen", "title": "Reuters Yemen duplicate",
             "domain": "reuters.com", "snippet": "Yemen war news and more.", "provider": "Prism",
             "subquery": "usa yemen war", "passages": ["Yemen war update."]},
            {"url": "https://blog.example.org/yemen", "title": "Random blog",
             "domain": "blog.example.org", "snippet": "Notes.", "provider": "Prism",
             "subquery": "usa yemen war", "passages": ["Notes."]},
            {"url": "https://en.wikipedia.org/wiki/Yemen", "title": "Yemen",
             "domain": "en.wikipedia.org", "snippet": "Yemen is a country.", "provider": "Prism",
             "subquery": "usa yemen war", "passages": ["Yemen is a country."]},
        ]
        ranked = ai_overview.rank_sources(candidates, "usa yemen war", max_sources=3)
        self.assertEqual(len(ranked), 3)
        urls = [item["url"] for item in ranked]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertEqual([item["id"] for item in ranked], [1, 2, 3])
        self.assertEqual(ranked[0]["marker"], "[1]")
        wikipedia = next(item for item in ranked if item["domain"] == "en.wikipedia.org")
        blog = next(item for item in ranked if item["domain"] == "blog.example.org")
        self.assertGreater(wikipedia["authority_score"], blog["authority_score"])
        reuters = next(item for item in ranked if item["domain"] == "reuters.com")
        self.assertIn("Gemini Search", reuters["provider"])
        self.assertIn("Prism", reuters["provider"])

    def test_retrieve_candidates_runs_local_and_web_in_parallel(self):
        calls = []
        def local_search(query, limit):
            calls.append(("local", query))
            return [{"url": "https://en.wikipedia.org/wiki/Yemen", "title": "Yemen",
                     "domain": "en.wikipedia.org", "snippet": "Yemen page.", "text": "Yemen country page."}]
        def web_search(query, limit):
            calls.append(("web", query))
            if query == "q2":
                raise RuntimeError("quota")
            return {"summary": "War summary.",
                    "sources": [{"title": "Reuters", "url": "https://www.reuters.com/world/yemen", "domain": "reuters.com"}]}
        candidates = ai_overview.retrieve_candidates(
            ["q1", "q2"], local_search, web_search, original_query="orig")
        self.assertIn(("local", "q1"), calls)
        self.assertIn(("web", "q1"), calls)
        urls = {item["url"] for item in candidates}
        self.assertEqual(urls, {"https://en.wikipedia.org/wiki/Yemen", "https://reuters.com/world/yemen"})
        self.assertTrue(all(item["passages"] for item in candidates))

    def test_normalize_web_result_keeps_parallel_provider_label(self):
        items = ai_overview._normalize_web_result({
            "provider": "Parallel Search",
            "docs": [{"url": "https://www.reuters.com/world/yemen", "title": "Reuters",
                      "provider": "Parallel Search", "snippet": "Yemen talks."}],
        }, "usa yemen war")
        self.assertEqual(items[0]["provider"], "Parallel Search")


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.sources = [
            {"id": 1, "title": "Reuters", "url": "https://reuters.com/a", "domain": "reuters.com",
             "snippet": "Yemen war report.", "passages": ["Yemen war report."]},
            {"id": 2, "title": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Yemen",
             "domain": "en.wikipedia.org", "snippet": "Yemen is a country.", "passages": ["Yemen is a country."]},
        ]

    def test_parse_synthesis_keeps_citations_and_sanitizes_bad_markers(self):
        parsed = ai_overview.parse_synthesis(
            json.dumps({
                "summary": "Fighting continues [1][9]. No marker here.",
                "bullets": ["Strike reported [2]", "No citation claim"],
                "table": {"headers": ["Side", "Goal"], "rows": [["US [1]", "Strike Houthis [2]"]]},
            }),
            self.sources,
        )
        self.assertEqual(parsed["summary"], "Fighting continues [1]. No marker here. [1]")
        self.assertEqual(parsed["sections"][0]["type"], "bullets")
        self.assertEqual(parsed["sections"][1]["type"], "table")
        self.assertNotIn("[9]", json.dumps(parsed))
        for item in parsed["sections"][0]["items"]:
            self.assertRegex(item, r"\[\d\]")
        self.assertTrue(set(parsed["inline_citation_ids"]) <= {1, 2})

    def test_parse_synthesis_keeps_combined_citation_markers(self):
        parsed = ai_overview.parse_synthesis(
            json.dumps({
                "summary": "Fighting continues [1, 2, 9]. Talks stalled.",
                "bullets": ["Strike reported [2, 2]"],
                "table": None,
            }),
            self.sources,
        )
        self.assertIn("[1, 2]", parsed["summary"])
        self.assertNotIn("9", parsed["summary"])
        self.assertIn("[2]", parsed["sections"][0]["items"][0])
        self.assertEqual(set(parsed["inline_citation_ids"]), {1, 2})

    def test_parse_synthesis_keeps_long_detailed_answers(self):
        summary = " ".join("This sentence gives an important detailed fact about the topic." for _ in range(28)) + " [1]"
        bullets = [f"Detailed point {i} gives a separate fact about the topic. [2]" for i in range(9)]
        parsed = ai_overview.parse_synthesis(
            json.dumps({"summary": summary, "bullets": bullets, "table": None}), self.sources)
        self.assertGreater(len(parsed["summary"]), 1400)
        self.assertEqual(len(parsed["sections"][0]["items"]), 9)
        self.assertIn("[2]", parsed["sections"][0]["items"][8])

    def test_parse_synthesis_handles_plain_text_fallback(self):
        parsed = ai_overview.parse_synthesis("Fighting continues [1].\n- Talks stalled [2]\n- Exports low", self.sources)
        self.assertIn("Fighting continues [1].", parsed["summary"])
        self.assertEqual(len(parsed["sections"][0]["items"]), 2)
        self.assertTrue(all("[1]" in item or "[2]" in item for item in parsed["sections"][0]["items"]))

    def test_parse_synthesis_returns_none_for_empty_output(self):
        self.assertIsNone(ai_overview.parse_synthesis("", self.sources))
        self.assertIsNone(ai_overview.parse_synthesis("   ", self.sources))

    def test_synthesize_overview_prompt_contains_numbered_sources(self):
        captured = {}
        def gemini(prompt, model):
            captured["prompt"] = prompt
            captured["model"] = model
            return json.dumps(SYNTHESIS)
        result = ai_overview.synthesize_overview("usa yemen war", {"intent": "informational"}, self.sources, gemini)
        self.assertIn("[1] Reuters", captured["prompt"])
        self.assertIn("Use ONLY the numbered sources", captured["prompt"])
        self.assertIn("usa yemen war", captured["prompt"])
        self.assertEqual(result["summary"], SYNTHESIS["summary"])
        self.assertIsNone(ai_overview.synthesize_overview("q", {}, [], gemini))
        self.assertIsNone(ai_overview.synthesize_overview("q", {}, self.sources,
                                                          lambda prompt, model: (_ for _ in ()).throw(TimeoutError())))


class TTLTests(unittest.TestCase):
    def test_news_query_uses_news_ttl_and_evergreen_uses_long_ttl(self):
        self.assertEqual(ai_overview.overview_ttl("usa yemen war"), 86400)
        self.assertEqual(ai_overview.overview_ttl("what is photosynthesis"), 604800)
        self.assertEqual(ai_overview.overview_ttl(
            "photosynthesis", [{"domain": "reuters.com"}]), 86400)
        with patch.dict(os.environ, {"AI_OVERVIEW_NEWS_TTL": "60", "AI_OVERVIEW_EVERGREEN_TTL": "120"}, clear=False):
            self.assertEqual(ai_overview.overview_ttl("latest news"), 60)
            self.assertEqual(ai_overview.overview_ttl("photosynthesis"), 120)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.cache = {}
        self.seeded = []
        self.local_docs = [{
            "url": "https://en.wikipedia.org/wiki/Yemen", "title": "Yemen",
            "domain": "en.wikipedia.org", "snippet": "Yemen is a country in West Asia.",
            "text": "Yemen is a country in West Asia. A civil war started in 2014.",
        }]

    def _web(self, query, limit):
        return {
            "summary": "US strikes on Houthi targets in Yemen continue.",
            "sources": [
                {"title": "Reuters", "url": "https://www.reuters.com/world/yemen", "domain": "reuters.com"},
                {"title": "Yemen", "url": "https://en.wikipedia.org/wiki/Yemen", "domain": "en.wikipedia.org"},
            ],
        }

    def _cache_get(self, key):
        return self.cache.get(key)

    def _cache_set(self, key, query, payload, ttl):
        self.cache[key] = dict(payload, _ttl=ttl)

    def _run(self, query="usa yemen war", gemini=None, force=False, cache_get=None, cache_set=None):
        return ai_overview.generate_overview(
            query,
            local_docs=self.local_docs,
            local_count=len(self.local_docs),
            local_search=lambda q, limit: self.local_docs,
            web_search=self._web,
            seed_urls=lambda urls: self.seeded.extend(urls) or urls,
            cache_get=cache_get if cache_get is not None else self._cache_get,
            cache_set=cache_set if cache_set is not None else self._cache_set,
            gemini_call=gemini or fake_gemini(["usa yemen war timeline", "houthi strikes"], SYNTHESIS),
            force=force,
        )

    def test_full_pipeline_returns_cited_overview_and_seeds_sources(self):
        result = self._run()
        self.assertIsNotNone(result)
        self.assertIn("[1]", result["summary"])
        self.assertEqual(result["sources"][0]["marker"], "[1]")
        self.assertEqual(len(result["sources"]), 2)
        self.assertEqual(result["answer"]["kind"], "ai_overview")
        self.assertEqual(result["answer"]["label"], "AI Overview")
        self.assertEqual(result["answer"]["text"], result["summary"])
        self.assertFalse(result["cached"])
        self.assertEqual(set(result["seeded"]),
                         {"https://reuters.com/world/yemen", "https://en.wikipedia.org/wiki/Yemen"})
        self.assertEqual(result["ttl_seconds"], 86400)
        self.assertEqual(self.cache["usa yemen war"]["_ttl"], 86400)
        self.assertEqual(len(result["docs"]), 2)
        self.assertEqual(result["docs"][0]["provider"], "AI Overview")
        self.assertTrue(result["sub_queries"])
        self.assertEqual(result["trigger"]["intent"], "informational")

    def test_cache_hit_skips_retrieval_and_synthesis(self):
        first = self._run()
        second = self._run(gemini=lambda prompt, model: (_ for _ in ()).throw(AssertionError("no Gemini on cache hit")))
        self.assertTrue(second["cached"])
        self.assertEqual(second["seeded"], [])
        self.assertEqual(second["summary"], first["summary"])
        self.assertEqual(len(self.seeded), 2)

    def test_evergreen_topic_caches_for_seven_days(self):
        evergreen_web = lambda query, limit: {
            "summary": "Photosynthesis uses light to make food.",
            "sources": [{"title": "Photosynthesis", "url": "https://en.wikipedia.org/wiki/Photosynthesis",
                         "domain": "en.wikipedia.org"}],
        }
        result = ai_overview.generate_overview(
            "what is photosynthesis", local_docs=self.local_docs, local_count=1,
            local_search=lambda q, limit: self.local_docs, web_search=evergreen_web,
            cache_get=self._cache_get, cache_set=self._cache_set,
            gemini_call=fake_gemini(["photosynthesis process"], {
                "summary": "Photosynthesis uses light to make food. [1]",
                "bullets": ["Plants need sunlight and water. [1]"], "table": None}),
        )
        self.assertEqual(result["ttl_seconds"], 604800)

    def test_navigational_query_still_gets_overview(self):
        result = self._run(query="example.com")
        self.assertIsNotNone(result)
        self.assertEqual(result["trigger"]["intent"], "navigational")

    def test_no_sources_falls_back_to_gemini_direct_answer(self):
        direct = {
            "summary": "No indexed pages were found. Gemini says the answer is unknown. [1]",
            "bullets": ["Fact from model knowledge. [1]"],
            "table": None,
        }
        prompts = []
        def gemini(prompt, model):
            prompts.append(prompt)
            if "query planner" in prompt:
                return json.dumps(["q1"])
            return json.dumps(direct)
        result = ai_overview.generate_overview(
            "rare unknown topic", local_count=0, local_search=lambda q, limit: [],
            web_search=lambda q, limit: {}, cache_get=self._cache_get,
            cache_set=self._cache_set, gemini_call=gemini)
        self.assertIsNotNone(result)
        self.assertEqual(result["sources"], [])
        self.assertFalse(result["grounded"])
        self.assertNotIn("[1]", result["summary"])
        self.assertIn("general knowledge", result["note"])
        self.assertEqual(result["answer"]["kind"], "ai_overview")
        self.assertEqual(result["answer"]["text"], result["summary"])
        self.assertEqual(result["docs"], [])
        self.assertIn("general knowledge", " ".join(prompts))
        cached = ai_overview.generate_overview(
            "rare unknown topic", local_count=0, local_search=lambda q, limit: [],
            web_search=lambda q, limit: {},
            gemini_call=lambda prompt, model: (_ for _ in ()).throw(AssertionError("no Gemini on cache hit")),
            cache_get=self._cache_get, cache_set=self._cache_set)
        self.assertTrue(cached["cached"])
        self.assertEqual(cached["sources"], [])

    def test_graceful_failure_when_synthesis_returns_nothing(self):
        def no_synthesis_gemini(prompt, model):
            return json.dumps(["q1", "q2"]) if "query planner" in prompt else ""
        self.assertIsNone(self._run(gemini=no_synthesis_gemini))

    def test_callback_errors_do_not_break_generation(self):
        def broken(*args, **kwargs):
            raise RuntimeError("boom")
        result = ai_overview.generate_overview(
            "usa yemen war", local_count=0,
            local_search=lambda q, limit: self.local_docs,
            web_search=self._web,
            seed_urls=broken, cache_get=broken, cache_set=broken,
            gemini_call=fake_gemini(["q1"], SYNTHESIS),
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["seeded"], [])
        self.assertFalse(result["cached"])


class FollowupTests(unittest.TestCase):
    def test_followup_uses_original_sources_and_citations(self):
        sources = [
            {"title": "Reuters", "url": "https://www.reuters.com/world/yemen", "domain": "reuters.com",
             "snippet": "US strikes hit Houthi targets."},
            {"title": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Yemen", "domain": "en.wikipedia.org",
             "snippet": "Yemen is a country in West Asia."},
        ]
        captured = {}
        def gemini(prompt, model):
            captured["prompt"] = prompt
            return json.dumps({"answer": "Strikes target launch sites [1].", "used_source_ids": [1, 7]})
        answer = ai_overview.answer_followup("what are the targets?", "usa yemen war",
                                             "Fighting continues [1].", sources, gemini)
        self.assertIn("usa yemen war", captured["prompt"])
        self.assertIn("https://reuters.com/world/yemen", captured["prompt"])
        self.assertEqual(answer["kind"], "ai_overview_followup")
        self.assertEqual(answer["text"], "Strikes target launch sites [1].")
        self.assertEqual([item["id"] for item in answer["sources"]], [1])
        self.assertRegex(answer["text"], r"\[1\]")

    def test_followup_without_sources_answers_from_general_knowledge(self):
        captured = {}
        def gemini(prompt, model):
            captured["prompt"] = prompt
            return json.dumps({"answer": "General answer from knowledge.", "used_source_ids": []})
        answer = ai_overview.answer_followup("tell me more", "rare unknown topic",
                                             "Short overview. [1]", [], gemini)
        self.assertIn("general knowledge", captured["prompt"])
        self.assertNotIn("Sources:", captured["prompt"])
        self.assertEqual(answer["text"], "General answer from knowledge.")
        self.assertNotIn("[1]", answer["text"])
        self.assertEqual(answer["sources"], [])
        self.assertIn("general knowledge", answer["note"])

    def test_followup_failure_and_empty_question(self):
        sources = [{"title": "R", "url": "https://reuters.com/a", "domain": "reuters.com"}]
        self.assertIsNone(ai_overview.answer_followup("  ", "q", "", sources, lambda p, m: "{}"))
        self.assertIsNone(ai_overview.answer_followup("why?", "q", "",
                                                      sources, lambda p, m: (_ for _ in ()).throw(RuntimeError())))
        self.assertIsNone(ai_overview.answer_followup("why?", "q", "", sources, lambda p, m: ""))


class GroqFallbackTests(unittest.TestCase):
    def test_default_call_uses_groq_when_gemini_has_no_key(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                body = {"choices": [{"message": {"content": '{"summary":"ok"}'}}]}
                return json.dumps(body).encode("utf-8")

        def fake_urlopen(request, timeout=0):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["auth"] = request.get_header("Authorization")
            return FakeResponse()

        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "groq-key"}, clear=False), \
             patch.object(ai_overview.urllib.request, "urlopen", side_effect=fake_urlopen):
            text = ai_overview._default_gemini_call("Return JSON.", "gemini-test")
        self.assertEqual(text, '{"summary":"ok"}')
        self.assertEqual(captured["url"], ai_overview.GROQ_API_URL)
        self.assertEqual(captured["auth"], "Bearer groq-key")
        self.assertEqual(captured["body"]["model"], ai_overview.GROQ_DEFAULT_MODEL)
        self.assertEqual(captured["body"]["response_format"], {"type": "json_object"})


    def test_default_call_uses_zai_when_gemini_and_groq_have_no_key(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                body = {"choices": [{"message": {"content": '{"summary":"ok"}'}}]}
                return json.dumps(body).encode("utf-8")

        def fake_urlopen(request, timeout=0):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["auth"] = request.get_header("Authorization")
            return FakeResponse()

        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "",
                                     "ZAI_API_KEY": "zai-key"}, clear=False), \
             patch.object(ai_overview.urllib.request, "urlopen", side_effect=fake_urlopen):
            text = ai_overview._default_gemini_call("Return JSON.", "gemini-test")
        self.assertEqual(text, '{"summary":"ok"}')
        self.assertEqual(captured["url"], ai_overview.ZAI_API_URL)
        self.assertEqual(captured["auth"], "Bearer zai-key")
        self.assertEqual(captured["body"]["model"], ai_overview.ZAI_DEFAULT_MODEL)
        self.assertEqual(captured["body"]["response_format"], {"type": "json_object"})


class ServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "frontier.db"
        self.seeds_path = Path(self.tmp.name) / "seeds.txt"
        self.seeds_path.write_text("https://example.org/old\n", encoding="utf-8")
        patcher = patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-key",
            "PARALLEL_API_KEY": "",
            "FRONTIER_DB": str(self.db_path),
            "SEEDS_FILE": str(self.seeds_path),
        }, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _web(self, query, limit):
        return {
            "summary": "Fighting in Yemen continues.",
            "sources": [
                {"title": "Reuters", "url": "https://www.reuters.com/world/yemen", "domain": "reuters.com"},
                {"title": "Yemen", "url": "https://en.wikipedia.org/wiki/Yemen", "domain": "en.wikipedia.org"},
            ],
        }

    def test_generate_ai_overview_caches_in_frontier_and_auto_seeds(self):
        gemini = fake_gemini(["usa yemen war timeline", "houthi strikes"], SYNTHESIS)
        with patch("ai_overview._default_gemini_call", side_effect=gemini), \
             patch.object(server, "prism_live", return_value={"docs": [], "answer": None, "called": True}), \
             patch.object(server, "gemini_web_search", side_effect=self._web):
            first = server.generate_ai_overview("USA   Yemen War", [], 0, 5)
            second = server.generate_ai_overview("usa yemen war", [], 0, 5)
        self.assertIsNotNone(first)
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(second["seeded"], [])
        self.assertEqual(set(first["seeded"]),
                         {"https://reuters.com/world/yemen", "https://en.wikipedia.org/wiki/Yemen"})
        seed_text = self.seeds_path.read_text(encoding="utf-8")
        self.assertEqual(seed_text.count("https://reuters.com/world/yemen"), 1)
        with server.Frontier(str(self.db_path)) as frontier:
            self.assertIn("https://reuters.com/world/yemen", frontier.all_urls())
            cached = frontier.ai_cache_get("usa yemen war")
        self.assertEqual(cached["summary"], first["summary"])

    def test_search_web_uses_gemini_direct_answer_for_unknown_result(self):
        direct = {
            "summary": "Gemini answer for an unknown topic.",
            "sections": [{"type": "bullets", "items": ["Key point."]}],
            "sources": [],
            "citations": [],
            "docs": [],
            "answer": {"text": "Gemini answer for an unknown topic.", "kind": "ai_overview",
                       "label": "AI Overview", "sources": [], "citations": [],
                       "note": "Answered by Gemini from general knowledge."},
            "cached": False,
            "seeded": [],
        }
        with patch.object(server, "prism_live", return_value={"docs": [], "answer": None, "called": True, "took_ms": 1.0}), \
             patch.object(server, "generate_ai_overview", return_value=direct), \
             patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "reddit_live", return_value={"docs": [], "called": False}), \
             patch.object(server, "movie_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "wikipedia_live", return_value={"docs": [], "called": True}):
            result = server.search_web("rare unknown topic")
        self.assertEqual(result["answer"]["kind"], "ai_overview")
        self.assertEqual(result["answer_source"], "AI Overview")
        self.assertEqual(result["ai_overview"]["summary"], "Gemini answer for an unknown topic.")

    def test_followup_adapter_returns_answer(self):
        with patch("ai_overview._default_gemini_call",
                   return_value=json.dumps({"answer": "Strikes hit launch sites [1].", "used_source_ids": [1]})):
            answer = server.followup_ai_overview(
                "what are the targets?", "usa yemen war", "Fighting continues [1].",
                [{"title": "Reuters", "url": "https://www.reuters.com/world/yemen", "domain": "reuters.com"}])
        self.assertEqual(answer["text"], "Strikes hit launch sites [1].")
        self.assertEqual(answer["sources"][0]["domain"], "reuters.com")


if __name__ == "__main__":
    unittest.main()
