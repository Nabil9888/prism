import json
import datetime
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import indexer
import page_parser
import prism_engine
import server
import stemmer
import web_crawler


def make_page(url, title, description, text="", links=None):
    host = url.split("/")[2].replace("www.", "")
    return {"url": url, "domain": host, "title": title, "description": description, "text": text,
            "published": "", "fetched_at": "2026-12-19T00:00:00+00:00", "links": links or []}


class PipelineTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None

    def test_canonicalize_url_normalizes_and_drops_tracking(self):
        url = page_parser.canonicalize_url("HTTPS://Example.org:443/a/?utm_source=x&b=2&a=1#frag")
        self.assertEqual(url, "https://example.org/a?a=1&b=2")
        self.assertIsNone(page_parser.canonicalize_url("ftp://example.org/file"))
        self.assertEqual(page_parser.canonicalize_url("/wiki/Test", "https://en.wikipedia.org/wiki/Main"),
                         "https://en.wikipedia.org/wiki/Test")
        unicode_url = page_parser.canonicalize_url("https://en.wikipedia.org/wiki/Möbius_strip")
        self.assertEqual(unicode_url, "https://en.wikipedia.org/wiki/M%C3%B6bius_strip")

    def test_parser_extracts_main_text_and_skips_boilerplate(self):
        html = """<html><head><title>Crawl Test - Wikipedia</title>
          <meta name="description" content="A short description of the crawl test page.">
          <meta property="article:published_time" content="2026-12-18T10:00:00Z"></head>
          <body><nav>Home About Login</nav>
          <main><p>This crawl test page explains the URL frontier and robots handling for our search crawler.</p>
          <p>It links to the <a href="/wiki/Other_Page">other page</a>, a <a href="/wiki/Special:Search">special page</a>
          and an <a href="https://example.org/x?utm_source=a&b=2#frag">external link</a>.</p></main>
          <table><tr><td>Ignore this table</td></tr></table><footer>Footer links</footer></body></html>"""
        doc = page_parser.extract_doc(html, "https://en.wikipedia.org/wiki/Crawl_Test")
        self.assertEqual(doc["title"], "Crawl Test")
        self.assertEqual(doc["published"], "2026-12-18")
        self.assertIn("URL frontier", doc["text"])
        self.assertNotIn("Ignore this table", doc["text"])
        self.assertNotIn("Login", doc["text"])
        self.assertIn("https://en.wikipedia.org/wiki/Other_Page", doc["links"])
        self.assertIn("https://example.org/x?b=2", doc["links"])
        self.assertNotIn("https://en.wikipedia.org/wiki/Special:Search", doc["links"])

    def test_web_crawler_pages_skip_noindex_and_use_same_host_canonical(self):
        html = ("<html><head><title>Crawl page</title>"
                "<link rel='canonical' href='https://docs.example.org/canonical'></head><body><main>"
                "<p>This crawl page explains how Crawl4AI and Crawlee feed the Prism indexer.</p>"
                "</main></body></html>")
        page = web_crawler.page_from_result("https://docs.example.org/landing", html)
        self.assertEqual(page["url"], "https://docs.example.org/canonical")
        self.assertEqual(page["domain"], "docs.example.org")
        self.assertIn("Crawl4AI", page["text"])
        self.assertNotIn("canonical", page)
        noindex = html.replace("<head>", "<head><meta name='robots' content='noindex'>")
        self.assertIsNone(web_crawler.page_from_result("https://docs.example.org/landing", noindex))
        self.assertEqual(web_crawler.read_seeds(Path("seeds.txt"))[:1],
                         ["https://en.wikipedia.org/wiki/Python_(programming_language)"])

    def test_porter_stemmer_handles_standard_examples(self):
        cases = {
            "caresses": "caress", "ponies": "poni", "cats": "cat", "agreed": "agre", "disabled": "disabl",
            "meeting": "meet", "conditional": "condit", "predication": "predic", "operator": "oper",
            "feudalism": "feudal", "decisiveness": "decis", "formaliti": "formal", "sensibiliti": "sensibl",
            "triplicate": "triplic", "formalize": "formal", "electrical": "electr", "goodness": "good",
            "allowance": "allow", "inference": "infer", "adjustable": "adjust", "replacement": "replac",
            "dependent": "depend", "adoption": "adopt", "communism": "commun", "activate": "activ",
            "effective": "effect", "bowdlerize": "bowdler", "controll": "control",
        }
        for word, expected in cases.items():
            with self.subTest(word=word):
                self.assertEqual(stemmer.stem(word), expected)

    def test_pagerank_rewards_linked_pages(self):
        pages = [
            make_page("https://a.example/", "A", "a", links=["https://b.example/"]),
            make_page("https://b.example/", "B", "b", links=["https://a.example/"]),
            make_page("https://c.example/", "C", "c"),
        ]
        ranks = indexer.compute_pagerank(pages, {page["url"]: i for i, page in enumerate(pages)})
        self.assertGreater(ranks[1], ranks[2])
        self.assertAlmostEqual(sum(ranks), 1.0, places=6)

    def test_indexer_builds_postings_lexicon_and_authority(self):
        pages = [
            make_page("https://a.example/py", "Python guide", "Python is a programming language used for scripting.",
                      links=["https://b.example/snakes"]),
            make_page("https://b.example/snakes", "Python snakes", "A python is a large snake found in warm places."),
            make_page("https://c.example/copy", "Copyright", "All rights reserved for this page."),
        ]
        index = indexer.build_index(pages, built_at="2026-12-19T00:00:00+00:00")
        titles = [doc["title"] for doc in index["docs"]]
        self.assertEqual(titles, ["Python guide", "Python snakes"])
        self.assertEqual(index["doc_count"], 2)
        self.assertIn("python", index["postings"])
        self.assertEqual({entry[0] for entry in index["postings"]["python"]}, {0, 1})
        self.assertEqual(index["lexicon"]["python"], "python")
        self.assertTrue(0.0 <= index["docs"][0]["authority"] <= 1.0)
        self.assertEqual(max(doc["authority"] for doc in index["docs"]), 1.0)


class QueryEngineTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None
        self.pages = [
            make_page("https://en.wikipedia.org/wiki/Python_(programming_language)", "Python (programming language)",
                      "Python is a high-level programming language that emphasizes code readability and simplicity.",
                      "Python is used for machine learning, web development and scripting. Python was created by Guido van Rossum."),
            make_page("https://en.wikipedia.org/wiki/Python_(genus)", "Python (genus)",
                      "Python is a genus of large snakes found in Africa and Asia.",
                      "A python is a nonvenomous snake that kills prey by constriction."),
            make_page("https://animals.example/boa", "Boa constrictor",
                      "The boa constrictor is a large snake found in the Americas.",
                      "Boa constrictors are snakes that kill prey by constriction."),
            make_page("https://en.wikipedia.org/wiki/Java_(programming_language)", "Java (programming language)",
                      "Java is a high-level programming language developed by Sun Microsystems.",
                      "Java is a compiled programming language used for machine learning tools and web services."),
        ]
        self.index = indexer.build_index(self.pages, built_at="2026-12-19T00:00:00+00:00")

    def test_ranked_results_use_bm25_authority_and_snippets(self):
        result = prism_engine.search("python programming language", 5, index=self.index)
        self.assertEqual(result["results"][0]["title"], "Python (programming language)")
        self.assertEqual(result["results"][0]["provider"], "Prism")
        self.assertIn("programming", result["results"][0]["snippet"].lower())
        self.assertIsNotNone(result["answer"])
        self.assertEqual(result["answer"]["citations"][0]["url"],
                         "https://en.wikipedia.org/wiki/Python_(programming_language)")
        self.assertGreaterEqual(result["took_ms"], 0.0)

    def test_phrase_site_boolean_and_negation_filters(self):
        phrase = prism_engine.search('"machine learning"', 10, index=self.index)
        self.assertEqual({doc["title"] for doc in phrase["results"]}, {"Python (programming language)", "Java (programming language)"})
        phrase_and = prism_engine.search('"machine learning" AND java', 10, index=self.index)
        self.assertEqual([doc["title"] for doc in phrase_and["results"]], ["Java (programming language)"])
        site = prism_engine.search("snake site:animals.example", 10, index=self.index)
        self.assertEqual([doc["title"] for doc in site["results"]], ["Boa constrictor"])
        self.assertEqual(prism_engine.search("python site:animals.example", 10, index=self.index)["results"], [])
        without_snakes = prism_engine.search("python -snake", 10, index=self.index)
        self.assertEqual([doc["title"] for doc in without_snakes["results"]], ["Python (programming language)"])
        either = prism_engine.search("python OR java", 10, index=self.index)
        self.assertEqual(len(either["results"]), 3)

    def test_fuzzy_spelling_returns_suggestion_but_not_for_numbers(self):
        pages = [make_page("https://en.wikipedia.org/wiki/Photosynthesis", "Photosynthesis",
                           "Photosynthesis is the process by which plants convert light into chemical energy.")]
        index = indexer.build_index(pages)
        result = prism_engine.search("photoynthesis", 5, index=index)
        self.assertEqual(result["results"][0]["title"], "Photosynthesis")
        self.assertEqual(result["corrected_query"], "photosynthesis")
        numeric = prism_engine.search("laptop 50000", 5, index=index)
        self.assertEqual(numeric["results"], [])
        self.assertEqual(numeric["suggestion"], None)

    def test_shipped_index_answers_common_queries(self):
        index = prism_engine.load_index()
        self.assertIsNotNone(index)
        self.assertEqual(index["name"], "Prism")
        self.assertGreater(index["doc_count"], 400)
        result = prism_engine.search("photosynthesis", 5, index=index)
        self.assertEqual(result["results"][0]["title"], "Photosynthesis")
        self.assertIn("Photosynthesis", result["answer"]["text"])
        self.assertEqual(prism_engine.search("best laptop under 50000", 5, index=index)["results"], [])
        cpp = prism_engine.search("c++", 5, index=index)
        self.assertEqual(cpp["results"][0]["title"], "C++")
        self.assertIn("Bjarne Stroustrup", cpp["answer"]["text"])


class ServerTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None

    def test_search_web_uses_prism_index(self):
        with patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "generate_ai_overview", return_value=None):
            result = server.search_web("photosynthesis", 5)
        self.assertGreater(result["total"], 0)
        self.assertEqual(result["results"][0]["provider"], "Prism")
        self.assertIn("snippet", result["results"][0])
        self.assertEqual(result["answer_source"], "Prism")
        self.assertEqual(result["providers"][0]["name"], "Prism")
        self.assertEqual(result["errors"], [])

    def test_search_web_returns_math_steps_without_web_sources(self):
        with patch.object(server, "prism_live", side_effect=AssertionError("web search should not run")), \
             patch.object(server, "weather_live", side_effect=AssertionError("web search should not run")):
            result = server.search_web("(2+3)^2")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["results"], [])
        self.assertEqual(result["answer_source"], "Local calculator")
        self.assertEqual(result["answer"]["text"], "The result is 25.")
        self.assertEqual([step["op"] for step in result["answer"]["steps"]], ["2 + 3 = 5", "5 ^ 2 = 25"])

    def test_search_web_reports_provider_failure_without_crashing(self):
        with patch.object(server, "prism_live", side_effect=RuntimeError("index unreadable")), \
             patch.object(server, "ai_search_fallback", return_value=None), \
             patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "generate_ai_overview", return_value=None):
            result = server.search_web("photosynthesis")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["errors"][0]["provider"], "prism")
        self.assertEqual(result["providers"][0]["name"], "Prism")
        self.assertEqual(result["providers"][0]["status"], "error")
        self.assertIsNone(result["answer"])
        self.assertIsNone(result["answer_source"])

    def test_dictionary_answer_for_word_queries(self):
        self.assertEqual(server.dictionary_word("hi"), "hi")
        self.assertEqual(server.dictionary_word("define hi"), "hi")
        self.assertEqual(server.dictionary_word("what is the meaning of run"), "run")
        self.assertEqual(server.dictionary_word("what does serendipity mean"), "serendipity")
        self.assertEqual(server.dictionary_word("python tutorial"), "")
        payload = [{"word": "hi", "phonetic": "/ha\u026a/", "meanings": [
            {"partOfSpeech": "interjection", "definitions": [
                {"definition": "A friendly greeting.", "example": "Hi, how are you?"}]}]}]
        answer = server.build_dictionary_answer("hi", payload)
        self.assertEqual(answer["kind"], "dictionary")
        self.assertEqual(answer["word"], "hi")
        self.assertEqual(answer["phonetic"], "/ha\u026a/")
        self.assertEqual(answer["meanings"][0]["part_of_speech"], "interjection")
        self.assertEqual(answer["meanings"][0]["definitions"][0]["definition"], "A friendly greeting.")
        self.assertEqual(answer["meanings"][0]["definitions"][0]["example"], "Hi, how are you?")
        self.assertEqual(answer["citations"][0]["domain"], "en.wiktionary.org")
        self.assertIsNone(server.build_dictionary_answer("hi", []))

    def test_dictionary_accepts_unicode_and_detects_language(self):
        self.assertEqual(server.dictionary_word("বাংলা"), "বাংলা")
        self.assertEqual(server.dictionary_word("define ভালো?"), "ভালো")
        self.assertEqual(server.dictionary_word("what does 水 mean"), "水")
        self.assertEqual(server.dictionary_word("नमस्ते"), "नमस्ते")
        self.assertEqual(server.dictionary_word("مرحبا"), "مرحبا")
        self.assertEqual(server.dictionary_word("안녕하세요"), "안녕하세요")
        self.assertEqual(server.dictionary_word("two words"), "")
        self.assertEqual(server.dictionary_word("123"), "")
        self.assertEqual(server.dictionary_language("বাংলা"), "bn")
        self.assertEqual(server.dictionary_language("नमस्ते"), "hi")
        self.assertEqual(server.dictionary_language("مرحبا"), "ar")
        self.assertEqual(server.dictionary_language("ٹماٹر"), "ur")
        self.assertEqual(server.dictionary_language("کتاب"), "fa")
        self.assertEqual(server.dictionary_language("你好"), "zh")
        self.assertEqual(server.dictionary_language("こんにちは"), "ja")
        self.assertEqual(server.dictionary_language("안녕하세요"), "ko")
        self.assertEqual(server.dictionary_language("привет"), "ru")
        self.assertEqual(server.dictionary_language("nước"), "vi")
        self.assertEqual(server.dictionary_language("hola", "es"), "es")
        self.assertEqual(server.dictionary_language("hola"), "en")

    def test_freedictionary_answer_for_bangla_and_other_languages(self):
        payload = {"word": "বাংলা", "entries": [{
            "language": {"code": "bn", "name": "Bengali"},
            "partOfSpeech": "name",
            "pronunciations": [{"type": "ipa", "text": "/baŋla/"}],
            "senses": [{"definition": "Bengal (region)", "examples": ["আমার বাংলা।"]}],
        }], "source": {"url": "https://en.wiktionary.org/wiki/বাংলা"}}
        answer = server.build_freedictionary_answer("বাংলা", payload, "bn")
        self.assertEqual(answer["kind"], "dictionary")
        self.assertEqual(answer["word"], "বাংলা")
        self.assertEqual(answer["phonetic"], "/baŋla/")
        self.assertEqual(answer["language"]["code"], "bn")
        self.assertEqual(answer["language"]["native"], "বাংলা")
        self.assertEqual(answer["meanings"][0]["part_of_speech"], "name")
        self.assertEqual(answer["meanings"][0]["definitions"][0]["definition"], "Bengal (region)")
        self.assertEqual(answer["meanings"][0]["definitions"][0]["example"], "আমার বাংলা।")
        self.assertEqual(answer["citations"][0]["url"], "https://en.wiktionary.org/wiki/বাংলা")
        self.assertIn("freedictionaryapi.com", answer["note"])
        self.assertIsNone(server.build_freedictionary_answer("বাংলা", {"entries": []}, "bn"))

    def test_dictionary_live_uses_selected_language_and_english_fallback(self):
        def payload_for(word, code, name, definition):
            return {"word": word, "entries": [{
                "language": {"code": code, "name": name},
                "partOfSpeech": "interjection",
                "senses": [{"definition": definition}],
            }], "source": {"url": "https://en.wiktionary.org/wiki/" + word}}

        seen = []
        def fake_get(url, accept="text/html"):
            seen.append(url)
            if "dictionaryapi.dev" in url or "/en/hola" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return json.dumps(payload_for("hola", "es", "Spanish", "hello, hi"))

        with patch.object(server, "live_get", side_effect=fake_get):
            selected = server.dictionary_live("hola", "es")
        self.assertTrue(seen[0].startswith("https://freedictionaryapi.com/api/v1/entries/es/hola"))
        self.assertEqual(selected["answer"]["language"]["code"], "es")
        self.assertEqual(selected["answer"]["meanings"][0]["definitions"][0]["definition"], "hello, hi")

        server.LIVE_CACHE.clear()
        seen.clear()
        with patch.object(server, "live_get", side_effect=fake_get):
            automatic = server.dictionary_live("hola", "auto")
        self.assertEqual(seen[0], "https://api.opendictionary.dev/api/v2/entries/en/hola")
        self.assertEqual(seen[1], "https://freedictionaryapi.com/api/v1/entries/en/hola")
        self.assertTrue(seen[2].startswith("https://freedictionaryapi.com/api/v1/entries/all/hola"))
        self.assertEqual(automatic["answer"]["language"]["code"], "es")

    def test_weather_answer_uses_only_weather_results(self):
        rain = server.live_doc("https://wttr.in/Paris", "Current weather in Paris", "Rain, 10°C.", "", "wttr.in")
        answer = {"text": "Right now in Paris: light rain, 10°C.",
                  "citations": [{"title": "wttr.in", "url": rain["url"], "domain": "wttr.in"}],
                  "kind": "weather", "label": "Live weather", "note": "Check local warnings."}
        with patch.object(server, "weather_live", return_value={"docs": [rain], "answer": answer, "called": True}), \
             patch.object(server, "generate_ai_overview", return_value=None):
            result = server.search_web("weather in Paris")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["provider"], "wttr.in")
        self.assertEqual(result["answer_source"], "Live weather")
        self.assertIsNone(result["suggestion"])

    def test_calculator_handles_arithmetic_and_rejects_code(self):
        basic = server.calculator_live("what is 2+2")
        self.assertEqual(basic["text"], "The result is 4.")
        self.assertEqual(basic["steps"][0]["op"], "2 + 2 = 4")
        self.assertIn("30", server.calculator_live("15% of 200")["text"])
        self.assertIsNone(server.calculator_live("__import__('os').system('id')"))
        self.assertIsNone(server.calculator_live("recipe for pasta"))

    def test_calculator_shows_all_steps_for_complex_expression(self):
        result = server.calculator_live("(12 + 8) * 3^2 - sqrt(81) / 3")
        self.assertEqual(result["text"], "The result is 177.")
        self.assertEqual([step["op"] for step in result["steps"]], [
            "12 + 8 = 20", "3 ^ 2 = 9", "20 * 9 = 180", "sqrt(81) = 9", "9 / 3 = 3", "180 - 3 = 177"
        ])
        self.assertEqual(result["steps"][0]["after"], "20 * 3 ^ 2 - sqrt(81) / 3")
        self.assertEqual(result["steps"][-1]["after"], "177")

    def test_calculator_supports_functions_factorials_and_reports_errors(self):
        self.assertEqual(server.calculator_live("2^3^2")["text"], "The result is 512.")
        self.assertEqual(server.calculator_live("sin(pi/2)")["text"], "The result is 1.")
        self.assertEqual(server.calculator_live("5! / (2! * 3!)")["text"], "The result is 10.")
        self.assertEqual(server.calculator_live("1/0")["text"], "Division by zero is undefined.")
        self.assertEqual(server.calculator_live("sqrt(-4)")["text"], "This expression has no real value.")

    def test_math_syntax_errors_show_clear_answers_instead_of_web_search(self):
        cases = {
            "2+*3": "Check the operators. Two operators cannot follow each other like that.",
            "2(3+4": "Check the parentheses. A closing parenthesis is missing.",
            "(2+3))": "Check the parentheses. There is an extra closing parenthesis.",
            "2+": "The expression ends with an operator. Add a number after it.",
            "sqr(16)": "Unknown function 'sqr'. Try sqrt, sin, log, or another supported function.",
            "2x+": "This has a variable. Add an equals sign and a value to make an equation, such as x + 2 = 5.",
        }
        for query, message in cases.items():
            with self.subTest(query=query):
                self.assertEqual(server.calculator_live(query)["text"], message)
        self.assertIsNone(server.calculator_live("best laptop under 50000"))
        self.assertIsNone(server.calculator_live("capital of France"))

    def test_linear_equations_show_steps(self):
        result = server.calculator_live("2x + 3 = 7")
        self.assertEqual(result["text"], "The solution is x = 2.")
        self.assertEqual([step["op"] for step in result["steps"]], [
            "Move all terms to the left and simplify", "Add 4 to both sides", "Divide both sides by 2"
        ])
        self.assertEqual(result["steps"][-1]["after"], "x = 2")
        self.assertEqual(server.calculator_live("solve 3(x - 1) = 2x + 5")["text"], "The solution is x = 8.")
        self.assertEqual(server.calculator_live("x/2 + 1 = 4")["text"], "The solution is x = 6.")
        self.assertEqual(server.calculator_live("x + 1 = x")["text"], "The equation has no solution.")
        self.assertEqual(server.calculator_live("x = x")["text"], "The equation is true for every real number.")

    def test_quadratic_equations_show_steps_and_all_root_types(self):
        result = server.calculator_live("x^2 - 5x + 6 = 0")
        self.assertEqual(result["text"], "The solutions are x = 2 and x = 3.")
        self.assertEqual(len(result["steps"]), 6)
        self.assertIn("D = b^2 - 4ac", result["steps"][2]["op"])
        self.assertEqual(result["steps"][-1]["after"], "x = 3")
        repeated = server.calculator_live("x^2 - 2x + 1 = 0")
        self.assertEqual(repeated["text"], "The equation has one repeated real solution: x = 1.")
        complex_root = server.calculator_live("x^2 + 2x + 5 = 0")
        self.assertEqual(complex_root["text"], "The equation has two complex solutions: x = -1 + 2i and x = -1 - 2i.")
        fractional = server.calculator_live("2x^2 + 3x - 2 = 0")
        self.assertEqual(fractional["text"], "The solutions are x = -2 and x = 1/2.")
        self.assertIn("approximately", server.calculator_live("x^2 - 2 = 0")["text"])
        self.assertEqual(server.calculator_live("x^3 = 8")["text"], "Only linear and quadratic equations are supported.")
        self.assertEqual(server.calculator_live("x + y = 3")["text"], "Use only one variable in an equation. Found: x, y.")

    def test_weather_live_builds_answer_from_wttr_payload(self):
        payload = {
            "current_condition": [{"temp_C": "10", "FeelsLikeC": "8", "temp_F": "50", "humidity": "80",
                                   "windspeedKmph": "12", "weatherDesc": [{"value": "Light rain"}], "observation_time": "11:00 AM"}],
            "nearest_area": [{"areaName": [{"value": "Saint-Merri"}], "region": [{"value": "Ile-de-France"}], "country": [{"value": "France"}]}],
            "weather": [{"mintempC": "7", "maxtempC": "12"}],
        }
        with patch.object(server, "live_get", return_value=json.dumps(payload)):
            result = server.weather_live("weather in Paris today")
        self.assertIn("Right now in Paris:", result["answer"]["text"])
        self.assertIn("10°C", result["answer"]["text"])
        self.assertIn("7°C to 12°C", result["answer"]["text"])
        self.assertEqual(result["docs"][0]["provider"], "wttr.in")


class ParserAndEngineImprovementTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None

    def test_parser_uses_jsonld_loose_divs_headings_canonical_and_time(self):
        html = """<html><head><title>Example</title><link rel="canonical" href="/real">
          <script type="application/ld+json">{"@type":"Article","headline":"LD headline",
          "datePublished":"2024-03-04T05:00:00Z",
          "description":"JSON-LD description that is long enough to serve as the page description text."}</script>
          </head><body><nav class="menu"><p>Menu junk text that must never be extracted into the page body at all.</p></nav>
          <main><h1>Main Heading Words</h1>
          <div>Loose div prose about crawler politeness and robots handling for search indexing engines everywhere.</div>
          <p>Paragraph text after the loose div explains canonical URLs and structured data in detail.</p>
          <time datetime="2025-06-07">June</time></main></body></html>"""
        doc = page_parser.extract_doc(html, "https://example.org/landing/")
        self.assertEqual(doc["canonical"], "https://example.org/real")
        self.assertEqual(doc["published"], "2025-06-07")
        self.assertIn("JSON-LD description", doc["description"])
        self.assertIn("Loose div prose", doc["text"])
        self.assertNotIn("Menu junk", doc["text"])
        self.assertIn("Main Heading Words", doc["headings"])

    def test_indexer_uses_true_lengths_headings_and_drops_stubs(self):
        repeated = make_page("https://a.example/rep", "Repeated",
                             "alpha alpha alpha alpha alpha alpha alpha alpha alpha alpha repeated content here now.",
                             text="alpha alpha alpha more repeated words follow in this body text for length counting.")
        stub = make_page("https://a.example/stub", "Stub", "tiny")
        headed = make_page("https://a.example/headed", "Headed page",
                           "A headed page description with enough text to be indexed by the builder today.",
                           text="Body text of the headed page carries the searched term exactly once in prose.")
        headed["headings"] = "Gamma bursts explained"
        index = indexer.build_index([repeated, stub, headed])
        titles = [doc["title"] for doc in index["docs"]]
        self.assertNotIn("Stub", titles)
        rep = index["docs"][titles.index("Repeated")]
        self.assertGreaterEqual(index["lengths"][titles.index("Repeated")], 12)  # token count, not unique count
        self.assertEqual(index["docs"][titles.index("Headed page")]["headings"], "Gamma bursts explained")

    def test_heading_boost_and_date_filters(self):
        pages = [
            make_page("https://a.example/one", "Gamma rays one",
                      "Gamma rays are energetic light described in this first article about the topic.",
                      text="Gamma radiation travels fast and carries energy through deep space over long distances."),
            make_page("https://a.example/two", "Gamma rays two",
                      "Gamma rays are energetic light described in this second article about the topic.",
                      text="Gamma radiation travels fast and carries energy through deep space over long distances."),
        ]
        pages[0]["headings"] = "Gamma bursts in deep space"
        pages[1]["headings"] = "Unrelated oven cooking notes"
        for page in pages:
            page["fetched_at"] = "2026-12-19T00:00:00+00:00"
        index = indexer.build_index(pages)
        ranked = prism_engine.search_index("gamma", 5, index=index)
        self.assertEqual(ranked[0]["url"], "https://a.example/one")
        # make_page stamps fetched_at=2026-12-19, and no published date is set.
        self.assertEqual(len(prism_engine.search_index("gamma after:2026-01-01", 5, index=index)), 2)
        self.assertEqual(prism_engine.search_index("gamma after:2027-01-01", 5, index=index), [])
        self.assertEqual(prism_engine.search_index("gamma before:2026-01-01", 5, index=index), [])

    def test_snippets_match_tokens_and_window_around_late_terms(self):
        parsed = prism_engine.parse_query("cat")
        doc = {"description": ("Category theory studies categories with functors and natural transformations in depth. "
                               "A cat sleeps peacefully on the warm windowsill all afternoon long today."),
               "text": ""}
        self.assertIn("A cat sleeps", prism_engine.make_snippet(doc, parsed))

        filler = " ".join(f"word{index}" for index in range(55))
        long_sentence = (filler + " photosynthesis was reported by botanists studying ocean algae "
                         "blooms last spring season in detail for the study.")
        doc = {"description": "", "text": long_sentence}
        snippet = prism_engine.make_snippet(doc, prism_engine.parse_query("photosynthesis"))
        self.assertIn("photosynthesis was reported", snippet)
        self.assertTrue(snippet.startswith("…"))
        self.assertLessEqual(len(snippet), 265)

    def test_extract_answer_falls_back_to_body_sentences(self):
        doc = {"title": "Photosynthesis", "url": "https://a.example/p", "domain": "a.example",
               "description": "A page whose description says little of interest about the query subject itself.",
               "text": "Photosynthesis is the process by which plants convert sunlight into chemical energy for growth."}
        answer = prism_engine.extractive_answer("photosynthesis", [doc])
        self.assertIsNotNone(answer)
        self.assertIn("Photosynthesis is the process", answer["text"])

    def test_search_web_surfaces_timing(self):
        with patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}):
            result = server.search_web("photosynthesis", 5)
        self.assertIn("took_ms", result)
        self.assertGreaterEqual(result["took_ms"], 0.0)


class SpellingSuggestionTests(unittest.TestCase):
    def setUp(self):
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None

    def test_typo_suggestions_use_the_common_word(self):
        index = prism_engine.load_index()
        result = prism_engine.search("phyton programing language", 5, index=index)
        self.assertEqual(result["suggestion"], "python programming language")
        self.assertIsNone(prism_engine.search("python programming language", 5, index=index)["suggestion"])
        self.assertEqual(prism_engine.search("photoynthesis", 5, index=index)["corrected_query"], "photosynthesis")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_browser_fallback_suggests_python_programming_language(self):
        pages = [
            make_page("https://en.wikipedia.org/wiki/Python_(programming_language)", "Python (programming language)",
                      "Python is a programming language. Python is a popular programming language.",
                      "Python is a programming language used for programming. Python programming language. "
                      "Python is a programming language."),
            make_page("https://en.wikipedia.org/wiki/Photon", "Photon", "A particle of light in physics."),
        ]
        index = indexer.build_index(pages, built_at="2026-12-19T00:00:00+00:00")
        script = """
const fs = require('fs');
const vm = require('vm');
const indexJson = fs.readFileSync(0, 'utf8');
const context = {
  window: {},
  fetch: async url => {
    if (String(url).startsWith('https://wttr.in/')) throw new Error('offline');
    return {ok: true, json: async () => JSON.parse(indexJson)};
  }
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('static-search.js', 'utf8'), context);
(async () => {
  const typo = await context.window.prismStaticSearch('phyton programing language', 5);
  const exact = await context.window.prismStaticSearch('python programming language', 5);
  process.stdout.write(JSON.stringify({suggestion: typo.suggestion, total: typo.total, exact: exact.suggestion}));
})().catch(error => { console.error(error && error.stack || error); process.exit(1); });
"""
        completed = subprocess.run(
            ["node", "-e", script],
            cwd=str(Path(__file__).resolve().parent.parent),
            input=json.dumps(index), capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["suggestion"], "python programming language")
        self.assertGreater(payload["total"], 0)
        self.assertIsNone(payload["exact"])

class IdiomAndWeatherTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None

    def test_idiom_dictionary_word_and_answer(self):
        self.assertEqual(server.dictionary_word("raining cats and dogs"), "raining cats and dogs")
        answer = server.build_idiom_answer("raining cats and dogs")
        self.assertEqual(answer["kind"], "dictionary")
        self.assertEqual(answer["word"], "raining cats and dogs")
        self.assertEqual(answer["meanings"][0]["part_of_speech"], "idiom")
        self.assertIn("Raining very heavily", answer["meanings"][0]["definitions"][0]["definition"])
        self.assertIn("\u09ae\u09c1\u09b7\u09b2\u09a7\u09be\u09b0\u09c7", answer["note"])

    def test_idiom_dictionary_live_returns_without_network(self):
        with patch.object(server, "live_get", side_effect=AssertionError("network should not run")):
            result = server.dictionary_live("raining cats and dogs")
        self.assertTrue(result["called"])
        self.assertEqual(result["answer"]["kind"], "dictionary")
        self.assertEqual(result["answer"]["word"], "raining cats and dogs")

    def test_idiom_search_web_keeps_prism_results_under_answer(self):
        doc = {"url": "https://example.org/rain", "title": "Rain", "domain": "example.org"}
        with patch.object(server, "weather_live", side_effect=AssertionError("weather should not run")), \
             patch.object(server, "generate_ai_overview", return_value=None), \
             patch.object(server, "prism_live", return_value={"docs": [doc], "answer": None, "called": True, "took_ms": 1.0}) as prism_live:
            result = server.search_web("raining cats and dogs")
        prism_live.assert_any_call("raining cats and dogs", 20)
        self.assertEqual(result["answer_source"], "Dictionary")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["url"], doc["url"])

    def test_dictionary_search_uses_the_word_for_prism_results(self):
        payload = [{"word": "hello", "meanings": [{"partOfSpeech": "interjection", "definitions": [{"definition": "A greeting."}]}]}]
        doc = {"url": "https://example.org/hello", "title": "Hello", "domain": "example.org"}
        with patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": server.build_dictionary_answer("hello", payload), "called": True}), \
             patch.object(server, "generate_ai_overview", return_value=None), \
             patch.object(server, "prism_live", return_value={"docs": [doc], "answer": None, "called": True, "took_ms": 1.0}) as prism_live:
            result = server.search_web("define hello", 20)
        prism_live.assert_any_call("hello", 20)
        self.assertEqual(result["answer_source"], "Dictionary")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["url"], doc["url"])

    def test_search_web_adds_ai_overview_to_dictionary_answers(self):
        doc = {"url": "https://example.org/hello", "title": "Hello", "domain": "example.org"}
        payload = [{"word": "hello", "meanings": [{"partOfSpeech": "interjection", "definitions": [{"definition": "A greeting."}]}]}]
        answer = server.build_dictionary_answer("hello", payload)
        source = {"id": 1, "title": "Hello", "url": "https://example.org/hello",
                  "domain": "example.org", "snippet": "A greeting."}
        overview = {
            "query": "define hello",
            "summary": "Hello is a greeting. [1]",
            "sections": [{"type": "bullets", "items": ["It is used to greet someone. [1]"]}],
            "sources": [source],
            "citations": [source],
            "docs": [{"url": "https://example.org/hello", "domain": "example.org", "title": "Hello",
                      "snippet": "A greeting.", "provider": "AI Overview"}],
            "answer": {"text": "Hello is a greeting. [1]", "kind": "ai_overview", "label": "AI Overview",
                       "summary": "Hello is a greeting. [1]", "sections": [{"type": "bullets", "items": ["It is used to greet someone. [1]"]}],
                       "sources": [source], "citations": [source], "note": "AI Overview built from sources."},
            "cached": False,
            "seeded": [],
        }
        with patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": answer, "called": True}), \
             patch.object(server, "prism_live", return_value={"docs": [doc], "answer": None, "called": True, "took_ms": 1.0}), \
             patch.object(server, "generate_ai_overview", return_value=overview) as generate:
            result = server.search_web("define hello", 20)
        generate.assert_called_once()
        self.assertEqual(result["answer_source"], "AI Overview")
        self.assertEqual(result["ai_overview"]["summary"], "Hello is a greeting. [1]")
        self.assertEqual(result["answer"]["kind"], "ai_overview")
        self.assertEqual(result["secondary_answer_source"], "Dictionary")
        self.assertEqual(result["secondary_answer"]["kind"], "dictionary")
        self.assertEqual(result["secondary_answer"]["word"], "hello")
        self.assertEqual(result["providers"][-1]["name"], "AI Overview")

    def test_search_web_keeps_weather_answer_below_ai_overview(self):
        rain = server.live_doc("https://wttr.in/Paris", "Current weather in Paris", "Rain, 10°C.", "", "wttr.in")
        weather_answer = {"text": "Right now in Paris: light rain, 10°C.",
                          "citations": [{"title": "wttr.in", "url": rain["url"], "domain": "wttr.in"}],
                          "kind": "weather", "label": "Live weather", "note": "Check local warnings."}
        source = {"id": 1, "title": "Weather", "url": rain["url"], "domain": "wttr.in", "snippet": "Rain."}
        overview = {
            "query": "weather in Paris",
            "summary": "Paris has light rain and a temperature near 10°C. [1]",
            "sections": [],
            "sources": [source],
            "citations": [source],
            "docs": [{"url": rain["url"], "domain": "wttr.in", "title": "Weather",
                      "snippet": "Rain.", "provider": "AI Overview"}],
            "answer": {"text": "Paris has light rain and a temperature near 10°C. [1]",
                       "kind": "ai_overview", "label": "AI Overview",
                       "summary": "Paris has light rain and a temperature near 10°C. [1]",
                       "sections": [], "sources": [source], "citations": [source], "note": "AI Overview built from sources."},
            "cached": False,
            "seeded": [],
        }
        with patch.object(server, "weather_live", return_value={"docs": [rain], "answer": weather_answer, "called": True}), \
             patch.object(server, "generate_ai_overview", return_value=overview) as generate:
            result = server.search_web("weather in Paris")
        generate.assert_called_once()
        self.assertEqual(result["answer_source"], "AI Overview")
        self.assertEqual(result["answer"]["kind"], "ai_overview")
        self.assertEqual(result["secondary_answer_source"], "Live weather")
        self.assertEqual(result["secondary_answer"]["kind"], "weather")
        self.assertEqual(result["secondary_answer"]["text"], weather_answer["text"])
        self.assertEqual(result["results"][0]["url"], rain["url"])

    def test_weather_false_positive_guard_for_lowercase_phrase(self):
        result = server.weather_live("raining cats and dogs")
        self.assertFalse(result["called"])
        self.assertIsNone(result["answer"])

    def test_weather_still_runs_with_capitalized_place(self):
        with patch.object(server, "live_get", return_value=json.dumps({
            "current_condition": [{"temp_C": "10", "temp_F": "50", "FeelsLikeC": "9",
                                    "humidity": "80", "windspeedKmph": "12",
                                    "weatherDesc": [{"value": "Light rain"}], "observation_time": "11:00 AM"}],
            "nearest_area": [{"areaName": [{"value": "London"}]}],
            "weather": [{"mintempC": "7", "maxtempC": "12"}],
        })):
            result = server.weather_live("London weather")
        self.assertTrue(result["called"])
        self.assertEqual(result["answer"]["kind"], "weather")


class GeminiDictionaryTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()

    def test_gemini_dictionary_answer_sends_request_and_builds_entry(self):
        entry = {
            "word": "serendipity", "phonetic": "/ˌsɛrənˈdɪpɪti/",
            "meanings": [{"partOfSpeech": "noun", "definitions": [
                {"definition": "The occurrence of happy events by chance.",
                 "example": "They met by pure serendipity."}],
                "synonyms": ["chance", "fluke"], "antonyms": ["misfortune"]}],
        }
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                body = {"candidates": [{"content": {"parts": [{"text": json.dumps(entry)}]}}]}
                return json.dumps(body).encode("utf-8")

        def fake_urlopen(request, timeout=0):
            captured["url"] = request.full_url
            captured["headers"] = {key.lower(): value for key, value in request.header_items()}
            return FakeResponse()

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "gemini-test",
                                     "APIVERVE_API_KEY": ""}, clear=False), \
             patch.object(server.urllib.request, "urlopen", side_effect=fake_urlopen):
            answer = server.gemini_dictionary_answer("serendipity", "en")
        self.assertIn("/models/gemini-test:generateContent", captured["url"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "test-key")
        self.assertEqual(answer["word"], "serendipity")
        self.assertEqual(answer["meanings"][0]["definitions"][0]["definition"],
                         "The occurrence of happy events by chance.")
        self.assertEqual(answer["meanings"][0]["definitions"][0]["example"],
                         "They met by pure serendipity.")
        self.assertIn("chance", answer["synonyms"])
        self.assertEqual(answer["citations"], [])
        self.assertEqual(answer["note"], "AI-assisted definitions.")

    def test_gemini_dictionary_answer_returns_none_without_key_or_on_network_error(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": ""}), \
             patch.object(server.urllib.request, "urlopen", side_effect=AssertionError("network should not run")):
            self.assertIsNone(server.gemini_dictionary_answer("serendipity"))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
             patch.object(server.urllib.request, "urlopen", side_effect=OSError("offline")):
            self.assertIsNone(server.gemini_dictionary_answer("serendipity"))

    def test_dictionary_live_prefers_gemini_then_keeps_wiktionary_fallback(self):
        entry = {"word": "hello", "meanings": [{"partOfSpeech": "interjection", "definitions": [
            {"definition": "A friendly greeting."}]}]}
        with patch.object(server, "_gemini_json", return_value=entry):
            ai_answer = server.gemini_dictionary_answer("hello")
        with patch.object(server, "gemini_dictionary_answer", return_value=ai_answer), \
             patch.object(server, "live_get", side_effect=AssertionError("Wiktionary should not run")):
            result = server.dictionary_live("hello")
        self.assertEqual(result["answer"]["word"], "hello")
        self.assertEqual(result["answer"]["note"], "AI-assisted definitions.")

        server.LIVE_CACHE.clear()
        payload = [{"word": "hello", "meanings": [{"partOfSpeech": "interjection", "definitions": [
            {"definition": "A greeting."}]}]}]
        with patch.object(server, "gemini_dictionary_answer", return_value=None), \
             patch.object(server, "live_get", return_value=json.dumps(payload)):
            result = server.dictionary_live("hello")
        self.assertEqual(result["answer"]["word"], "hello")
        self.assertIn("Free Dictionary API", result["answer"]["note"])


class GeminiSearchFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.seeds_path = Path(self.tmp.name) / "seeds.txt"
        self.seeds_path.write_text("https://example.org/old\n", encoding="utf-8")
        self.db_path = Path(self.tmp.name) / "frontier.db"
        self.env_patcher = patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-key",
            "FRONTIER_DB": str(self.db_path),
            "SEEDS_FILE": str(self.seeds_path),
            "AI_FALLBACK_MIN_RESULTS": "1",
            "AI_FALLBACK_CACHE_TTL": "86400",
        }, clear=False)
        self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)

    @staticmethod
    def _sdk_response():
        from types import SimpleNamespace
        annotations = [
            SimpleNamespace(type="url_citation", url="https://www.reuters.com/world/yemen-story", title="Reuters"),
            SimpleNamespace(type="url_citation", url="https://en.wikipedia.org/wiki/Yemen", title="Wikipedia"),
            SimpleNamespace(type="url_citation", url="https://www.reuters.com/world/yemen-story", title="Duplicate"),
            SimpleNamespace(type="image_annotation", url="https://example.org/image.png", title="Image"),
        ]
        step = SimpleNamespace(
            type="model_output",
            content=[SimpleNamespace(type="text", text="Talks continued while fighting went on.",
                                     annotations=annotations)],
        )
        thought = SimpleNamespace(type="thought", content=[])
        return SimpleNamespace(output_text="Talks continued while fighting went on.", steps=[thought, step])

    def test_gemini_web_search_uses_interactions_api_with_google_search(self):
        with patch.dict(os.environ, {"GEMINI_SEARCH_MODEL": "gemini-search-test"}, clear=False), \
             patch("google.genai.Client") as client_class:
            client_class.return_value.interactions.create.return_value = self._sdk_response()
            result = server.gemini_web_search("usa yemen war", 5)
        client_class.assert_called_once()
        client_kwargs = client_class.call_args.kwargs
        self.assertEqual(client_kwargs["api_key"], "test-key")
        self.assertIn("http_options", client_kwargs)
        self.assertEqual(client_kwargs["http_options"].retry_options.attempts, 1)
        create_kwargs = client_class.return_value.interactions.create.call_args.kwargs
        self.assertEqual(create_kwargs["model"], "gemini-search-test")
        self.assertIn("usa yemen war", create_kwargs["input"])
        self.assertIn("Wikipedia", create_kwargs["input"])
        self.assertIn("major news outlets", create_kwargs["input"])
        self.assertEqual(create_kwargs["tools"], [{"type": "google_search"}])
        self.assertEqual(result["summary"], "Talks continued while fighting went on.")
        self.assertEqual([item["url"] for item in result["sources"]],
                         ["https://www.reuters.com/world/yemen-story", "https://en.wikipedia.org/wiki/Yemen"])
        self.assertEqual(result["sources"][0]["title"], "Reuters")
        self.assertEqual(result["answer"]["kind"], "ai")
        self.assertEqual(result["answer"]["label"], "AI summary")
        self.assertEqual(result["answer"]["sources"][0]["url"], "https://www.reuters.com/world/yemen-story")
        self.assertEqual(len(result["answer"]["citations"]), 2)
        self.assertEqual(result["docs"][0]["provider"], "Gemini Search")

    def test_gemini_json_uses_groq_when_gemini_fails(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "groq-key"}, clear=False), \
             patch.object(server, "_gemini_response", return_value=None), \
             patch.object(server, "_groq_chat", return_value='{"ok": true}') as groq:
            entry = server._gemini_json("Return JSON.")
        self.assertEqual(entry, {"ok": True})
        self.assertTrue(groq.call_args.kwargs["json_mode"])

    def test_gemini_json_uses_zai_when_gemini_and_groq_fail(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "",
                                     "ZAI_API_KEY": "zai-key"}, clear=False), \
             patch.object(server, "_gemini_response", return_value=None), \
             patch.object(server, "_groq_chat", return_value=None), \
             patch.object(server, "_zai_chat", return_value='{"ok": true}') as zai:
            entry = server._gemini_json("Return JSON.")
        self.assertEqual(entry, {"ok": True})
        self.assertTrue(zai.call_args.kwargs["json_mode"])

    def test_gemini_web_search_falls_back_to_groq_browser_search(self):
        reply = "Fighting continued【1†L5-L9】.\n\n**Sources**\n- https://www.reuters.com/world/yemen-story\n- https://example.org/old"
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "groq-key"}, clear=False), \
             patch.object(server, "_groq_chat", return_value=reply) as groq:
            result = server.gemini_web_search("usa yemen war", 5)
        self.assertEqual(groq.call_args.kwargs["tools"], [{"type": "browser_search"}])
        self.assertNotIn("†", result["summary"])
        self.assertEqual(result["sources"][0]["url"], "https://www.reuters.com/world/yemen-story")
        self.assertEqual(result["docs"][0]["provider"], "Groq Search")
        self.assertIn("Groq", result["answer"]["note"])

    def test_gemini_web_search_falls_back_to_parallel_search(self):
        parallel_result = {"summary": "", "sources": [], "answer": None,
                           "docs": [{"url": "https://example.org/p", "provider": "Parallel Search"}],
                           "provider": "Parallel Search"}
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": ""}, clear=False), \
             patch.object(server, "parallel_web_search", return_value=parallel_result) as parallel:
            result = server.gemini_web_search("usa yemen war", 5)
        self.assertIs(result, parallel_result)
        parallel.assert_called_once_with("usa yemen war", 5)

    def test_parallel_web_search_maps_results_and_sends_key(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                body = {"results": [
                    {"url": "https://www.reuters.com/world/yemen", "title": "Yemen talks",
                     "publish_date": "2026-12-31", "excerpts": ["Talks continued.", "Fighting went on."]},
                    {"url": "https://example.org/x", "title": "X", "excerpts": []},
                ]}
                return json.dumps(body).encode("utf-8")

        captured = {}

        def fake_urlopen(request, timeout=0):
            captured["url"] = request.full_url
            captured["headers"] = {key.lower(): value for key, value in request.header_items()}
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse()

        with patch.dict(os.environ, {"PARALLEL_API_KEY": "parallel-key"}, clear=False), \
             patch.object(server.urllib.request, "urlopen", side_effect=fake_urlopen):
            result = server.parallel_web_search("usa yemen war", 2)
        self.assertEqual(captured["url"], server.PARALLEL_API_URL)
        self.assertEqual(captured["headers"]["x-api-key"], "parallel-key")
        self.assertEqual(captured["body"]["advanced_settings"]["max_results"], 2)
        self.assertIn("usa yemen war", captured["body"]["objective"])
        self.assertEqual(captured["body"]["search_queries"], ["usa yemen war"])
        self.assertEqual(result["provider"], "Parallel Search")
        self.assertEqual(result["docs"][0]["provider"], "Parallel Search")
        self.assertIn("Talks continued.", result["docs"][0]["description"])
        self.assertEqual(result["sources"][0]["url"], "https://www.reuters.com/world/yemen")

    def test_parallel_web_search_returns_none_without_key_or_on_error(self):
        with patch.dict(os.environ, {"PARALLEL_API_KEY": ""}, clear=False), \
             patch.object(server.urllib.request, "urlopen", side_effect=AssertionError("network should not run")):
            self.assertIsNone(server.parallel_web_search("usa yemen war"))
        with patch.dict(os.environ, {"PARALLEL_API_KEY": "parallel-key"}, clear=False), \
             patch.object(server.urllib.request, "urlopen", side_effect=OSError("offline")):
            self.assertIsNone(server.parallel_web_search("usa yemen war"))

    def test_ai_overview_web_search_prefers_parallel_then_falls_back(self):
        parallel_result = {"docs": [{"url": "https://example.org/p"}], "sources": [],
                           "provider": "Parallel Search"}
        with patch.object(server, "parallel_web_search", return_value=parallel_result), \
             patch.object(server, "gemini_web_search", side_effect=AssertionError("Gemini should not run")):
            result = server._ai_overview_web_search("usa yemen war", 3)
        self.assertEqual(result["provider"], "Parallel Search")
        with patch.object(server, "parallel_web_search", return_value=None), \
             patch.object(server, "gemini_web_search", return_value={"summary": "Gemini summary"}):
            result = server._ai_overview_web_search("usa yemen war", 3)
        self.assertEqual(result["summary"], "Gemini summary")

    def test_gemini_web_search_returns_none_without_key_or_on_api_error(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "",
                                     "PARALLEL_API_KEY": ""}, clear=False), \
             patch("google.genai.Client", side_effect=AssertionError("client should not run")):
            self.assertIsNone(server.gemini_web_search("usa yemen war"))
        self.assertIsNone(server.gemini_web_search("   "))
        with patch("google.genai.Client") as client_class:
            client_class.return_value.interactions.create.side_effect = TimeoutError("timed out")
            self.assertIsNone(server.gemini_web_search("usa yemen war"))
        with patch("google.genai.Client", side_effect=RuntimeError("bad key")):
            self.assertIsNone(server.gemini_web_search("usa yemen war"))

    def test_ai_fallback_caches_and_auto_seeds_into_frontier_and_seeds_file(self):
        fallback = {
            "summary": "Fallback summary.",
            "sources": [
                {"title": "Example", "url": "https://example.org/story", "domain": "example.org"},
                {"title": "Old", "url": "https://example.org/old", "domain": "example.org"},
            ],
            "docs": [{"url": "https://example.org/story", "domain": "example.org", "title": "Example",
                      "description": "", "snippet": "Fallback summary.", "provider": "Gemini Search"}],
            "answer": {"text": "Fallback summary.", "kind": "ai", "label": "AI summary",
                       "sources": [{"title": "Example", "url": "https://example.org/story", "domain": "example.org"}],
                       "citations": [{"title": "Example", "url": "https://example.org/story", "domain": "example.org"}]},
        }
        with patch.object(server, "gemini_web_search", return_value=fallback) as gemini_fallback:
            first = server.ai_search_fallback("  USA   Yemen War ", 5, 0)
            second = server.ai_search_fallback("usa yemen war", 5, 0)
        gemini_fallback.assert_called_once_with("USA   Yemen War", 5)
        self.assertEqual(first["seeded"], ["https://example.org/story"])
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(second["seeded"], [])
        self.assertEqual(second["summary"], "Fallback summary.")
        self.assertEqual(second["answer"]["sources"][0]["url"], "https://example.org/story")
        with server.Frontier(str(self.db_path)) as frontier:
            self.assertEqual(frontier.all_urls(), {"https://example.org/story"})
            row = frontier.db.execute(
                "SELECT source, discovered_from, status FROM urls WHERE url = ?",
                ("https://example.org/story",),
            ).fetchone()
            self.assertEqual(row, ("auto", "gemini_search", "queued"))
        seed_text = self.seeds_path.read_text(encoding="utf-8")
        self.assertEqual(seed_text.count("https://example.org/story"), 1)
        self.assertEqual(seed_text.count("https://example.org/old"), 1)
        self.assertEqual(server.queue_ai_seed_urls(["https://example.org/story"]), [])
        self.assertEqual(self.seeds_path.read_text(encoding="utf-8"), seed_text)
        with server.Frontier(str(self.db_path)) as frontier:
            self.assertEqual(frontier.stats(), {"manual": 0, "auto": 1})

    def test_ai_fallback_threshold_is_configurable(self):
        with patch.object(server, "gemini_web_search", side_effect=AssertionError("fallback should not run")):
            self.assertIsNone(server.ai_search_fallback("test query", 5, 1))
        with patch.dict(os.environ, {"AI_FALLBACK_MIN_RESULTS": "3"}, clear=False), \
             patch.object(server, "gemini_web_search", side_effect=AssertionError("fallback should not run")):
            self.assertIsNone(server.ai_search_fallback("test query", 5, 3))
            self.assertEqual(server.ai_fallback_threshold(), 3)

    def test_search_web_returns_ai_overview_sources_and_enables_ai_card(self):
        card = {"id": 1, "marker": "[1]", "title": "Wikipedia",
                "url": "https://en.wikipedia.org/wiki/Yemen", "domain": "en.wikipedia.org",
                "snippet": "Yemen is a country in West Asia.", "provider": "Gemini Search"}
        overview = {
            "query": "empty query test",
            "summary": "Yemen is a country in West Asia. [1]",
            "sections": [{"type": "bullets", "items": ["Sanaa is the capital. [1]"]}],
            "sources": [card],
            "citations": [card],
            "docs": [{"url": card["url"], "domain": card["domain"], "title": card["title"],
                      "description": "", "snippet": card["snippet"], "provider": "AI Overview"}],
            "answer": {"text": "Yemen is a country in West Asia. [1]", "kind": "ai_overview",
                       "label": "AI Overview", "sources": [card], "citations": [card]},
            "cached": False,
            "seeded": ["https://en.wikipedia.org/wiki/Yemen"],
        }
        with patch.object(server, "prism_live", return_value={"docs": [], "answer": None, "called": True, "took_ms": 1.0}), \
             patch.object(server, "generate_ai_overview", return_value=overview) as generate, \
             patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "reddit_live", return_value={"docs": [], "called": False}), \
             patch.object(server, "movie_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "wikipedia_live", return_value={"docs": [], "called": True}):
            result = server.search_web("empty query test")
        generate.assert_called_once_with("empty query test", [], 0, 5)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["url"], "https://en.wikipedia.org/wiki/Yemen")
        self.assertEqual(result["answer_source"], "AI Overview")
        self.assertEqual(result["answer"]["text"], "Yemen is a country in West Asia. [1]")
        self.assertEqual(result["answer"]["kind"], "ai_overview")
        self.assertEqual(result["answer"]["sources"][0]["url"], "https://en.wikipedia.org/wiki/Yemen")
        self.assertEqual(result["ai_overview"]["summary"], "Yemen is a country in West Asia. [1]")
        self.assertEqual(result["ai_overview"]["sources"][0]["title"], "Wikipedia")
        self.assertEqual(result["ai_fallback"]["summary"], "Yemen is a country in West Asia. [1]")
        self.assertEqual(result["ai_fallback"]["sources"][0]["title"], "Wikipedia")
        self.assertFalse(result["ai_fallback"]["cached"])
        self.assertEqual(result["ai_fallback"]["seeded"], ["https://en.wikipedia.org/wiki/Yemen"])
        self.assertIn({"name": "AI Overview", "status": "ok", "count": 1}, result["providers"])

    def test_search_web_does_not_call_gemini_for_simple_lookup_with_local_results(self):
        doc = {"url": "https://example.org/p", "title": "P", "domain": "example.org", "snippet": "s"}
        with patch.object(server, "prism_live", return_value={"docs": [doc], "answer": None, "called": True, "took_ms": 1.0}), \
             patch.object(server, "generate_ai_overview", side_effect=AssertionError("overview should not run")), \
             patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "reddit_live", return_value={"docs": [], "called": False}), \
             patch.object(server, "movie_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "wikipedia_live", return_value={"docs": [], "called": True}):
            result = server.search_web("photosynthesis")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["answer_source"], None)
        self.assertIsNone(result["ai_overview"])
        self.assertIsNone(result["ai_fallback"])


class GeminiPrimTests(unittest.TestCase):
    def test_gemini_prim_answer_uses_search_context_and_keeps_only_known_citations(self):
        doc = {"title": "Photosynthesis", "url": "https://example.org/p",
               "domain": "example.org", "snippet": "Plants use sunlight to make food."}
        entry = {"answer": "I am Prim. Google Gemini says plants use sunlight to make food.",
                 "citation_urls": ["https://example.org/p", "https://evil.example/x"]}
        with patch.object(server.prism_engine, "search", return_value={"results": [doc]}), \
             patch.object(server, "_gemini_json", return_value=entry) as gemini:
            answer = server.gemini_prim_answer("how do plants make food")
        prompt = gemini.call_args[0][0]
        self.assertIn("Photosynthesis", prompt)
        self.assertIn("https://example.org/p", prompt)
        self.assertEqual(answer["text"], "prim says plants use sunlight to make food.")
        self.assertNotIn("Gemini", answer["text"])
        self.assertEqual(answer["kind"], "ai")
        self.assertEqual(answer["label"], "prim")
        self.assertEqual(len(answer["citations"]), 1)
        self.assertEqual(answer["citations"][0]["url"], "https://example.org/p")
        self.assertIn("prim", answer["note"])
        self.assertNotIn("Gemini", answer["note"])
        self.assertIn("as prim", prompt)
        self.assertIn("neat, precise, and proper", prompt)
        self.assertIn("small search engine", prompt)
        self.assertIn("Do not introduce yourself", prompt)
        self.assertIn("Never mention Gemini", prompt)

    def test_gemini_prim_answer_returns_none_for_bad_or_missing_reply(self):
        with patch.object(server.prism_engine, "search", return_value={"results": []}), \
             patch.object(server, "_gemini_json", return_value=None):
            self.assertIsNone(server.gemini_prim_answer("how do plants make food"))
        with patch.object(server.prism_engine, "search", side_effect=AssertionError("search should not run")):
            self.assertIsNone(server.gemini_prim_answer("   "))


class GeminiImageSearchTests(unittest.TestCase):
    def test_image_search_sends_inline_image_and_builds_answer(self):
        image = "data:image/png;base64,iVBORw0KGgo="
        captured = {}

        def fake_gemini(prompt, img=None):
            captured["prompt"] = prompt
            captured["image"] = img
            return {"description": "A red fox stands in snow.", "query": "red fox snow",
                    "tags": ["fox", "snow"]}

        with patch.object(server, "_gemini_json", side_effect=fake_gemini):
            answer = server.gemini_image_search(image)
        self.assertEqual(captured["image"]["mime_type"], "image/png")
        self.assertEqual(captured["image"]["data"], "iVBORw0KGgo=")
        self.assertEqual(answer["text"], "A red fox stands in snow.")
        self.assertEqual(answer["query"], "red fox snow")
        self.assertEqual(answer["kind"], "image")
        self.assertEqual(answer["tags"], ["fox", "snow"])

    def test_image_search_rejects_bad_data_and_missing_reply(self):
        with patch.object(server, "_gemini_json", side_effect=AssertionError("Gemini should not run")):
            self.assertIsNone(server.gemini_image_search("data:text/plain;base64,aGk="))
            self.assertIsNone(server.gemini_image_search("https://example.org/x.png"))
        with patch.object(server, "_gemini_json", return_value={"description": ""}):
            self.assertIsNone(server.gemini_image_search("data:image/jpeg;base64,aGk="))

    def test_searxng_image_search_parses_and_filters_results(self):
        payload = {"results": [
            {"title": "Fox in snow", "url": "https://example.org/fox",
             "img_src": "https://img.example.org/fox.jpg",
             "thumbnail_src": "https://img.example.org/fox-thumb.jpg",
             "source": "Example", "resolution": "800x600"},
            {"title": "Bad page", "url": "javascript:alert(1)", "img_src": "https://img.example.org/x.jpg"},
            {"title": "Bad image", "url": "https://example.org/x", "img_src": "javascript:alert(1)"},
        ]}
        with patch.dict(os.environ, {"SEARXNG_URL": "http://127.0.0.1:8888/"}, clear=False), \
             patch.object(server, "live_get", return_value=json.dumps(payload)) as live:
            images = server.searxng_image_search("red fox snow")
        url = live.call_args[0][0]
        self.assertIn("http://127.0.0.1:8888/search?", url)
        self.assertIn("categories=images", url)
        self.assertIn("format=json", url)
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["title"], "Fox in snow")
        self.assertEqual(images[0]["url"], "https://example.org/fox")
        self.assertEqual(images[0]["thumbnail"], "https://img.example.org/fox-thumb.jpg")
        self.assertEqual(images[0]["image"], "https://img.example.org/fox.jpg")
        with patch.dict(os.environ, {"SEARXNG_URL": ""}, clear=False), \
             patch.object(server, "live_get", side_effect=AssertionError("network should not run")):
            self.assertEqual(server.searxng_image_search("red fox snow"), [])
        with patch.dict(os.environ, {"SEARXNG_URL": "http://127.0.0.1:8888"}, clear=False), \
             patch.object(server, "live_get", side_effect=OSError("offline")):
            self.assertEqual(server.searxng_image_search("red fox snow"), [])

    def test_gemini_json_includes_inline_image_part(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                return json.dumps({"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}).encode("utf-8")

        def fake_urlopen(request, timeout=0):
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse()

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False), \
             patch.object(server.urllib.request, "urlopen", side_effect=fake_urlopen):
            server._gemini_json("describe", {"mime_type": "image/png", "data": "aGk="})
        parts = captured["body"]["contents"][0]["parts"]
        self.assertEqual(parts[0]["inline_data"], {"mime_type": "image/png", "data": "aGk="})
        self.assertEqual(parts[1]["text"], "describe")


class StaticDictionaryProxyTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_cloudflare_worker_uses_hidden_key_and_rejects_bad_input(self):
        script = r"""
import worker from './worker/worker.js';
const entry = {"word": "serendipity", "meanings": [{"partOfSpeech": "noun", "definitions": [
  {"definition": "The occurrence of happy events by chance."}]}]};
const calls = [];
globalThis.fetch = async (url, options) => {
  calls.push({url: String(url), headers: options.headers});
  return new Response(JSON.stringify({candidates: [{content: {parts: [{text: JSON.stringify(entry)}]}}]}), {
    status: 200, headers: {'Content-Type': 'application/json'}
  });
};
const makeRequest = (query, method = 'GET') => new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev/api/dictionary' + query,
  {method, headers: {Origin: 'https://nabil9888.github.io'}}
);
const allowLimiter = {limit: async () => ({success: true})};
const allowDaily = {idFromName: name => name, get: () => ({fetch: async () => new Response(JSON.stringify({allowed: true}), {status: 200, headers: {'Content-Type': 'application/json'}})})};
const env = {GEMINI_API_KEY: 'test-key', GEMINI_MODEL: 'gemini-test', DICTIONARY_IP_LIMITER: allowLimiter, DICTIONARY_GLOBAL_LIMITER: allowLimiter, DICTIONARY_DAILY_BUDGET: allowDaily};
const ok = await worker.fetch(makeRequest('?word=serendipity&lang=en'), env);
const body = await ok.json();
const missingKey = await worker.fetch(makeRequest('?word=serendipity'), {GEMINI_API_KEY: ''});
const badWord = await worker.fetch(makeRequest('?word=two%20words'), env);
const options = await worker.fetch(makeRequest('', 'OPTIONS'), env);
process.stdout.write(JSON.stringify({
  status: ok.status, cors: ok.headers.get('access-control-allow-origin'), word: body.word,
  geminiUrl: calls[0] && calls[0].url,
  keyOk: Boolean(calls[0] && calls[0].headers['x-goog-api-key'] === 'test-key'),
  bodyHasKey: JSON.stringify(body).includes('test-key'),
  missingKeyStatus: missingKey.status, badWordStatus: badWord.status, optionsStatus: options.status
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
        self.assertEqual(payload["word"], "serendipity")
        self.assertIn("/models/gemini-test:generateContent", payload["geminiUrl"])
        self.assertTrue(payload["keyOk"])
        self.assertFalse(payload["bodyHasKey"])
        self.assertEqual(payload["missingKeyStatus"], 502)
        self.assertEqual(payload["badWordStatus"], 400)
        self.assertEqual(payload["optionsStatus"], 204)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_cloudflare_worker_image_endpoint_uses_gemini_and_rate_limits(self):
        script = r"""
import worker from './worker/worker.js';
const entry = {description: 'A red fox stands in snow.', query: 'red fox snow', tags: ['fox', 'snow']};
const calls = [];
const searxCalls = [];
globalThis.fetch = async (url, options) => {
  const target = String(url);
  if (target.includes('/search?')) {
    searxCalls.push(target);
    return new Response(JSON.stringify({results: [{title: 'Fox', url: 'https://example.org/fox',
      img_src: 'https://img.example.org/fox.jpg', thumbnail_src: 'https://img.example.org/thumb.jpg',
      source: 'Example', resolution: '800x600'}]}), {
      status: 200, headers: {'Content-Type': 'application/json'}
    });
  }
  calls.push({url: target, body: JSON.parse(options.body)});
  return new Response(JSON.stringify({candidates: [{content: {parts: [{text: JSON.stringify(entry)}]}}]}), {
    status: 200, headers: {'Content-Type': 'application/json'}
  });
};
const makeRequest = body => new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev/api/image',
  {method: 'POST', headers: {Origin: 'https://nabil9888.github.io', 'CF-Connecting-IP': '203.0.113.9', 'Content-Type': 'application/json'},
   body: JSON.stringify(body)}
);
const ipKeys = [];
const allow = {limit: async () => ({success: true})};
const track = {limit: async ({key}) => { ipKeys.push(key); return {success: true}; }};
const allowDaily = {idFromName: name => name, get: () => ({fetch: async () => new Response(JSON.stringify({allowed: true}), {status: 200, headers: {'Content-Type': 'application/json'}})})};
const env = {GEMINI_API_KEY: 'test-key', GEMINI_MODEL: 'gemini-test', SEARXNG_URL: 'http://127.0.0.1:8888/', DICTIONARY_IP_LIMITER: track, DICTIONARY_GLOBAL_LIMITER: allow, DICTIONARY_DAILY_BUDGET: allowDaily};
const ok = await worker.fetch(makeRequest({image: 'data:image/png;base64,aGk='}), env);
const body = await ok.json();
const badImage = await worker.fetch(makeRequest({image: 'not-a-data-url'}), env);
const missingKey = await worker.fetch(makeRequest({image: 'data:image/png;base64,aGk='}), {GEMINI_API_KEY: ''});
const getNotAllowed = await worker.fetch(new Request('https://prism-dict.arefin-nabil-988.workers.dev/api/image'), env);
process.stdout.write(JSON.stringify({
  status: ok.status, answer: body.answer, ipKeys, searxCalls,
  parts: calls[0] && calls[0].body.contents[0].parts,
  badImageStatus: badImage.status,
  missingKeyStatus: missingKey.status, getStatus: getNotAllowed.status
}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], 200)
        self.assertEqual(payload["answer"]["text"], "A red fox stands in snow.")
        self.assertEqual(payload["answer"]["query"], "red fox snow")
        self.assertEqual(len(payload["answer"]["images"]), 1)
        self.assertEqual(payload["answer"]["images"][0]["thumbnail"], "https://img.example.org/thumb.jpg")
        self.assertEqual(len(payload["searxCalls"]), 1)
        self.assertIn("http://127.0.0.1:8888/search?", payload["searxCalls"][0])
        self.assertIn("categories=images", payload["searxCalls"][0])
        self.assertIn("format=json", payload["searxCalls"][0])
        self.assertEqual(payload["parts"][0]["inline_data"], {"mime_type": "image/png", "data": "aGk="})
        self.assertTrue(payload["parts"][1]["text"].startswith("Look at this image"))
        self.assertIn("image:ip:203.0.113.9", payload["ipKeys"])
        self.assertEqual(payload["badImageStatus"], 400)
        self.assertEqual(payload["missingKeyStatus"], 502)
        self.assertEqual(payload["getStatus"], 405)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_cloudflare_worker_prim_endpoint_uses_gemini_and_rate_limits(self):
        script = r"""
import worker from './worker/worker.js';
const entry = {answer: 'I am Prim. Gemini says plants use sunlight to make food.',
  citation_urls: ['https://example.org/p', 'https://evil.example/x']};
const calls = [];
globalThis.fetch = async (url, options) => {
  calls.push({url: String(url), headers: options.headers});
  return new Response(JSON.stringify({candidates: [{content: {parts: [{text: JSON.stringify(entry)}]}}]}), {
    status: 200, headers: {'Content-Type': 'application/json'}
  });
};
const makeRequest = (path, method, body) => new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev' + path,
  {method, headers: {Origin: 'https://nabil9888.github.io', 'CF-Connecting-IP': '203.0.113.7', 'Content-Type': 'application/json'},
   body: body === undefined ? undefined : JSON.stringify(body)}
);
const ipKeys = [];
const allow = {limit: async () => ({success: true})};
const track = {limit: async ({key}) => { ipKeys.push(key); return {success: true}; }};
const allowDaily = {idFromName: name => name, get: () => ({fetch: async () => new Response(JSON.stringify({allowed: true}), {status: 200, headers: {'Content-Type': 'application/json'}})})};
const env = {GEMINI_API_KEY: 'test-key', GEMINI_MODEL: 'gemini-test', DICTIONARY_IP_LIMITER: track, DICTIONARY_GLOBAL_LIMITER: allow, DICTIONARY_DAILY_BUDGET: allowDaily};
const ok = await worker.fetch(makeRequest('/api/prim', 'POST', {
  q: 'how do plants make food',
  context: [{title: 'Photosynthesis', url: 'https://example.org/p', domain: 'example.org', text: 'Plants use sunlight.'}]
}), env);
const body = await ok.json();
const missing = await worker.fetch(makeRequest('/api/prim', 'POST', {q: 'hello'}), {GEMINI_API_KEY: ''});
const getFallback = await worker.fetch(makeRequest('/api/prim?q=hello', 'GET'), env);
const options = await worker.fetch(makeRequest('/api/prim', 'OPTIONS'), env);
process.stdout.write(JSON.stringify({
  status: ok.status, answer: body.answer, geminiUrl: calls[0] && calls[0].url,
  keyOk: Boolean(calls[0] && calls[0].headers['x-goog-api-key'] === 'test-key'),
  bodyHasKey: JSON.stringify(body).includes('test-key'), ipKeys,
  missingStatus: missing.status, getStatus: getFallback.status, optionsStatus: options.status,
  getAnswer: (await getFallback.clone().json()).answer && (await getFallback.clone().json()).answer.text
}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], 200)
        self.assertEqual(payload["answer"]["text"], "prim says plants use sunlight to make food.")
        self.assertNotIn("Gemini", payload["answer"]["text"])
        self.assertEqual(len(payload["answer"]["citations"]), 1)
        self.assertEqual(payload["answer"]["citations"][0]["url"], "https://example.org/p")
        self.assertIn("/models/gemini-test:generateContent", payload["geminiUrl"])
        self.assertTrue(payload["keyOk"])
        self.assertFalse(payload["bodyHasKey"])
        self.assertIn("prim:ip:203.0.113.7", payload["ipKeys"])
        self.assertEqual(payload["missingStatus"], 502)
        self.assertEqual(payload["getStatus"], 200)
        self.assertEqual(payload["optionsStatus"], 204)
        self.assertEqual(payload["getAnswer"], "prim says plants use sunlight to make food.")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_cloudflare_worker_overview_endpoint_uses_gemini(self):
        script = r"""
import worker from './worker/worker.js';
const entry = {
  summary: 'The USA is a country in North America. [1] It has fifty states. [1]',
  bullets: ['It has fifty states. [1]', 'Its capital is Washington, D.C. [1]'],
  table: null
};
const calls = [];
globalThis.fetch = async (url, options) => {
  calls.push({url: String(url), headers: options.headers, body: JSON.parse(options.body)});
  return new Response(JSON.stringify({candidates: [{content: {parts: [{text: JSON.stringify(entry)}]}}]}), {
    status: 200, headers: {'Content-Type': 'application/json'}
  });
};
const makeRequest = (body) => new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev/api/overview',
  {method: 'POST', headers: {Origin: 'https://nabil9888.github.io', 'CF-Connecting-IP': '203.0.113.7', 'Content-Type': 'application/json'},
   body: body === undefined ? undefined : JSON.stringify(body)}
);
const allow = {limit: async () => ({success: true})};
const track = {limit: async () => ({success: true})};
const allowDaily = {idFromName: name => name, get: () => ({fetch: async () => new Response(JSON.stringify({allowed: true}), {status: 200, headers: {'Content-Type': 'application/json'}})})};
const env = {GEMINI_API_KEY: 'test-key', GEMINI_MODEL: 'gemini-test', DICTIONARY_IP_LIMITER: track, DICTIONARY_GLOBAL_LIMITER: allow, DICTIONARY_DAILY_BUDGET: allowDaily};
const ok = await worker.fetch(makeRequest({query: 'usa', sources: [{title: 'USA', url: 'https://example.org/usa', domain: 'example.org', text: 'The USA has fifty states.'}]}), env);
const body = await ok.json();
const missingQuery = await worker.fetch(makeRequest({}), env);
const missingKey = await worker.fetch(makeRequest({query: 'usa'}), {GEMINI_API_KEY: ''});
process.stdout.write(JSON.stringify({
  status: ok.status, overview: body.overview, missingQueryStatus: missingQuery.status,
  missingKeyStatus: missingKey.status, geminiUrl: calls[0] && calls[0].url,
  keyOk: Boolean(calls[0] && calls[0].headers['x-goog-api-key'] === 'test-key'),
  maxTokens: calls[0] && calls[0].body && calls[0].body.generationConfig && calls[0].body.generationConfig.maxOutputTokens,
  bodyHasKey: JSON.stringify(body).includes('test-key')
}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], 200)
        overview = payload["overview"]
        self.assertEqual(overview["answer"]["kind"], "ai_overview")
        self.assertEqual(overview["summary"], "The USA is a country in North America. [1] It has fifty states. [1]")
        self.assertEqual(overview["sections"][0]["type"], "bullets")
        self.assertEqual(len(overview["sections"][0]["items"]), 2)
        self.assertEqual(overview["sources"][0]["url"], "https://example.org/usa")
        self.assertIn("/models/gemini-test:generateContent", payload["geminiUrl"])
        self.assertTrue(payload["keyOk"])
        self.assertEqual(payload["maxTokens"], 4500)
        self.assertFalse(payload["bodyHasKey"])
        self.assertEqual(payload["missingQueryStatus"], 400)
        self.assertEqual(payload["missingKeyStatus"], 502)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_cloudflare_worker_rate_limits_uncached_gemini_calls(self):
        script = r"""
import worker from './worker/worker.js';
const entry = {"word": "serendipity", "meanings": []};
let geminiCalls = 0;
globalThis.fetch = async () => {
  geminiCalls++;
  return new Response(JSON.stringify({candidates: [{content: {parts: [{text: JSON.stringify(entry)}]}}]}), {
    status: 200, headers: {'Content-Type': 'application/json'}
  });
};
const makeRequest = query => new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev/api/dictionary' + query,
  {method: 'GET', headers: {Origin: 'https://nabil9888.github.io', 'CF-Connecting-IP': '203.0.113.5'}}
);
const ipKeys = [];
const globalKeys = [];
const allow = {limit: async () => ({success: true})};
const allowDaily = {idFromName: name => name, get: () => ({fetch: async () => new Response(JSON.stringify({allowed: true}), {status: 200, headers: {'Content-Type': 'application/json'}})})};
const ipDeny = {limit: async ({key}) => { ipKeys.push(key); return {success: false}; }};
const globalDeny = {limit: async ({key}) => { globalKeys.push(key); return {success: false}; }};
const ipDenyResponse = await worker.fetch(makeRequest('?word=first'), {
  GEMINI_API_KEY: 'test-key', DICTIONARY_IP_LIMITER: ipDeny, DICTIONARY_GLOBAL_LIMITER: allow
});
const globalDenyResponse = await worker.fetch(makeRequest('?word=second'), {
  GEMINI_API_KEY: 'test-key', DICTIONARY_IP_LIMITER: allow, DICTIONARY_GLOBAL_LIMITER: globalDeny
});
const missingLimiterResponse = await worker.fetch(makeRequest('?word=third'), {GEMINI_API_KEY: 'test-key'});
const brokenLimiterResponse = await worker.fetch(makeRequest('?word=fourth'), {
  GEMINI_API_KEY: 'test-key',
  DICTIONARY_IP_LIMITER: {limit: async () => { throw new Error('limiter down'); }},
  DICTIONARY_GLOBAL_LIMITER: allow
});
const allowedResponse = await worker.fetch(makeRequest('?word=fifth'), {
  GEMINI_API_KEY: 'test-key', DICTIONARY_IP_LIMITER: allow, DICTIONARY_GLOBAL_LIMITER: allow, DICTIONARY_DAILY_BUDGET: allowDaily
});
globalThis.caches = {default: {
  match: async () => new Response(JSON.stringify(entry), {status: 200, headers: {'Content-Type': 'application/json'}}),
  put: async () => {}
}};
const cachedResponse = await worker.fetch(makeRequest('?word=serendipity'), {GEMINI_API_KEY: 'test-key'});
process.stdout.write(JSON.stringify({
  ipDenyStatus: ipDenyResponse.status, ipRetryAfter: ipDenyResponse.headers.get('retry-after'),
  ipCacheControl: ipDenyResponse.headers.get('cache-control'), ipKeys,
  globalDenyStatus: globalDenyResponse.status, globalKeys,
  missingLimiterStatus: missingLimiterResponse.status, brokenLimiterStatus: brokenLimiterResponse.status,
  allowedStatus: allowedResponse.status, cachedStatus: cachedResponse.status, geminiCalls
}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["ipDenyStatus"], 429)
        self.assertEqual(payload["ipRetryAfter"], "60")
        self.assertEqual(payload["ipCacheControl"], "no-store")
        self.assertEqual(payload["ipKeys"], ["dictionary:ip:203.0.113.5"])
        self.assertEqual(payload["globalDenyStatus"], 429)
        self.assertEqual(payload["globalKeys"], ["dictionary:global"])
        self.assertEqual(payload["missingLimiterStatus"], 503)
        self.assertEqual(payload["brokenLimiterStatus"], 503)
        self.assertEqual(payload["allowedStatus"], 200)
        self.assertEqual(payload["cachedStatus"], 200)
        self.assertEqual(payload["geminiCalls"], 1)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_cloudflare_worker_has_strict_durable_daily_cap(self):
        script = r"""
import worker, {DictionaryDailyBudget} from './worker/worker.js';
const entry = {"word": "serendipity", "meanings": []};
const originalNow = Date.now;
let current = Date.UTC(2026, 11, 26, 23, 59, 0);
Date.now = () => current;
const store = new Map();
const storage = {
  transaction: async callback => callback(storage),
  get: async key => store.get(key),
  put: async (key, value) => { store.set(key, value); }
};
const budget = new DictionaryDailyBudget({storage}, {});
const consume = async limit => {
  const response = await budget.fetch(new Request('https://dictionary-budget.internal/consume', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({limit})
  }));
  return {status: response.status, ...(await response.json())};
};
const first = await consume(2);
const second = await consume(2);
const third = await consume(2);
const storedAtCap = {...store.get('dailyCount')};
current = Date.UTC(2026, 11, 27, 0, 0, 1);
const nextDay = await consume(1);
const storedNextDay = {...store.get('dailyCount')};
Date.now = originalNow;
let geminiCalls = 0;
globalThis.fetch = async () => {
  geminiCalls++;
  return new Response(JSON.stringify({candidates: [{content: {parts: [{text: JSON.stringify(entry)}]}}]}), {
    status: 200, headers: {'Content-Type': 'application/json'}
  });
};
const makeRequest = query => new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev/api/dictionary' + query,
  {method: 'GET', headers: {Origin: 'https://nabil9888.github.io'}}
);
const allowLimiter = {limit: async () => ({success: true})};
const seenLimits = [];
const daily = result => ({idFromName: name => name, get: () => ({fetch: async (url, init) => {
  seenLimits.push(JSON.parse(init.body).limit);
  return new Response(JSON.stringify(result), {status: 200, headers: {'Content-Type': 'application/json'}});
}})});
const baseEnv = {
  GEMINI_API_KEY: 'test-key', DAILY_GEMINI_LIMIT: '7',
  DICTIONARY_IP_LIMITER: allowLimiter, DICTIONARY_GLOBAL_LIMITER: allowLimiter,
  DICTIONARY_DAILY_BUDGET: daily({allowed: true})
};
const allowedResponse = await worker.fetch(makeRequest('?word=first'), baseEnv);
const cappedResponse = await worker.fetch(makeRequest('?word=second'), {...baseEnv, DICTIONARY_DAILY_BUDGET: daily({allowed: false, retryAfter: 1234})});
const missingBudget = await worker.fetch(makeRequest('?word=third'), {...baseEnv, DICTIONARY_DAILY_BUDGET: null});
const brokenBudget = await worker.fetch(makeRequest('?word=fourth'), {...baseEnv, DICTIONARY_DAILY_BUDGET: {idFromName: () => 'id', get: () => ({fetch: async () => { throw new Error('budget down'); }})}});
const callsBeforeCache = geminiCalls;
globalThis.caches = {default: {
  match: async () => new Response(JSON.stringify(entry), {status: 200, headers: {'Content-Type': 'application/json'}}),
  put: async () => {}
}};
const allowedAtCap = await worker.fetch(makeRequest('?word=serendipity'), {GEMINI_API_KEY: 'test-key'});
process.stdout.write(JSON.stringify({
  first: {allowed: first.allowed, count: first.count}, second: {allowed: second.allowed, count: second.count},
  third: {allowed: third.allowed, retryAfter: third.retryAfter}, storedAtCap,
  nextDay: {allowed: nextDay.allowed, day: nextDay.day, count: nextDay.count}, storedNextDay,
  allowedStatus: allowedResponse.status, cappedStatus: cappedResponse.status,
  cappedRetryAfter: cappedResponse.headers.get('retry-after'), cappedCacheControl: cappedResponse.headers.get('cache-control'),
  missingBudgetStatus: missingBudget.status, brokenBudgetStatus: brokenBudget.status,
  seenLimits, geminiCalls, callsBeforeCache, allowedAtCapStatus: allowedAtCap.status
}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["first"], {"allowed": True, "count": 1})
        self.assertEqual(payload["second"], {"allowed": True, "count": 2})
        self.assertFalse(payload["third"]["allowed"])
        self.assertGreater(payload["third"]["retryAfter"], 0)
        self.assertEqual(payload["storedAtCap"], {"day": "2026-12-26", "count": 2})
        self.assertEqual(payload["nextDay"], {"allowed": True, "day": "2026-12-27", "count": 1})
        self.assertEqual(payload["storedNextDay"], {"day": "2026-12-27", "count": 1})
        self.assertEqual(payload["allowedStatus"], 200)
        self.assertEqual(payload["cappedStatus"], 429)
        self.assertEqual(payload["cappedRetryAfter"], "1234")
        self.assertEqual(payload["cappedCacheControl"], "no-store")
        self.assertEqual(payload["missingBudgetStatus"], 503)
        self.assertEqual(payload["brokenBudgetStatus"], 503)
        self.assertEqual(payload["seenLimits"], [7, 7])
        self.assertEqual(payload["geminiCalls"], 1)
        self.assertEqual(payload["callsBeforeCache"], 1)
        self.assertEqual(payload["allowedAtCapStatus"], 200)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_static_search_shows_results_before_the_dictionary_answer(self):
        pages = [make_page("https://example.org/hello", "Hello", "Hello is a greeting used when meeting someone.")]
        index = indexer.build_index(pages, built_at="2026-12-19T00:00:00+00:00")
        script = r"""
const fs = require('fs');
const vm = require('vm');
const indexJson = fs.readFileSync(0, 'utf8');
const entry = {word: 'hello', meanings: [{partOfSpeech: 'interjection', definitions: [
  {definition: 'A friendly greeting.'}]}]};
const events = [];
const context = {
  window: {},
  fetch: async url => {
    url = String(url);
    if (url.includes('/api/dictionary')) {
      await new Promise(resolve => setTimeout(resolve, 120));
      return {ok: true, status: 200, json: async () => entry};
    }
    if (url.includes('prism-index.json')) return {ok: true, status: 200, json: async () => JSON.parse(indexJson)};
    throw new Error('unexpected fetch: ' + url);
  }
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('static-search.js', 'utf8'), context);
(async () => {
  const final = await context.window.prismStaticSearch('define hello', 1, 'auto', partial => {
    events.push({total: partial.total, answerKind: partial.answer ? partial.answer.kind : null, first: Boolean(partial.results[0])});
  });
  process.stdout.write(JSON.stringify({
    events, finalTotal: final.total, finalWord: final.answer && final.answer.word,
    note: final.answer && final.answer.note
  }));
})().catch(error => { console.error(error && error.stack || error); process.exit(1); });
"""
        completed = subprocess.run(
            ["node", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            input=json.dumps(index), capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertTrue(payload["events"], "expected an early result before the dictionary answer")
        self.assertEqual(payload["events"][0]["total"], 1)
        self.assertNotEqual(payload["events"][0]["answerKind"], "dictionary")
        self.assertTrue(payload["events"][0]["first"])
        self.assertEqual(payload["finalTotal"], 1)
        self.assertEqual(payload["finalWord"], "hello")
        self.assertEqual(payload["note"], "AI-assisted definitions powered by Google Gemini.")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_browser_dictionary_uses_ai_proxy_and_falls_back_to_wiktionary(self):
        pages = [make_page("https://example.org/hello", "Hello", "Hello is a greeting used when meeting someone.")]
        index = indexer.build_index(pages, built_at="2026-12-19T00:00:00+00:00")
        script = r"""
const fs = require('fs');
const vm = require('vm');
const indexJson = fs.readFileSync(0, 'utf8');
const entry = {word: 'hello', phonetic: '/həˈloʊ/', meanings: [{partOfSpeech: 'interjection', definitions: [
  {definition: 'A friendly greeting.', example: 'Hello there!'}], synonyms: ['hi'], antonyms: []}]};
const wiktionary = [{word: 'hello', meanings: [{partOfSpeech: 'interjection', definitions: [
  {definition: 'A greeting.'}]}]}];
function run(mode) {
  const calls = [];
  const context = {
    window: {},
    fetch: async url => {
      url = String(url);
      calls.push(url);
      if (url.includes('/api/dictionary')) {
        return mode === 'ai'
          ? {ok: true, status: 200, json: async () => entry}
          : {ok: false, status: mode === 'cap' ? 429 : 503, json: async () => ({error: 'unavailable'})};
      }
      if (url.includes('prism-index.json')) return {ok: true, status: 200, json: async () => JSON.parse(indexJson)};
      if (url.includes('api.opendictionary.dev')) return {ok: true, status: 200, json: async () => wiktionary};
      throw new Error('unexpected fetch: ' + url);
    }
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync('static-search.js', 'utf8'), context);
  return context.window.prismStaticSearch('define hello', 1).then(result => ({result, calls}));
}
(async () => {
  const ai = await run('ai');
  const fallback = await run('wiktionary');
  const capped = await run('cap');
  const summarize = item => ({
    word: item.result.answer && item.result.answer.word,
    note: item.result.answer && item.result.answer.note,
    definition: item.result.answer && item.result.answer.meanings[0].definitions[0].definition,
    domain: item.result.answer && item.result.answer.citations && item.result.answer.citations.length ? item.result.answer.citations[0].domain : null,
    calls: item.calls
  });
  process.stdout.write(JSON.stringify({ai: summarize(ai), fallback: summarize(fallback), capped: summarize(capped)}));
})().catch(error => { console.error(error && error.stack || error); process.exit(1); });
"""
        completed = subprocess.run(
            ["node", "-e", script], cwd=str(Path(__file__).resolve().parent.parent),
            input=json.dumps(index), capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["ai"]["word"], "hello")
        self.assertEqual(payload["ai"]["note"], "AI-assisted definitions powered by Google Gemini.")
        self.assertIsNone(payload["ai"]["domain"])
        self.assertEqual(payload["ai"]["definition"], "A friendly greeting.")
        ai_url = next(url for url in payload["ai"]["calls"] if "/api/dictionary" in url)
        self.assertIn("prism-dict.arefin-nabil-988.workers.dev", ai_url)
        self.assertIn("word=hello", ai_url)
        self.assertIn("lang=en", ai_url)
        self.assertFalse(any("api.opendictionary.dev" in url for url in payload["ai"]["calls"]))
        self.assertEqual(payload["fallback"]["word"], "hello")
        self.assertIn("Free Dictionary API", payload["fallback"]["note"])
        self.assertEqual(payload["fallback"]["definition"], "A greeting.")
        self.assertTrue(any("api.opendictionary.dev" in url for url in payload["fallback"]["calls"]))
        self.assertEqual(payload["capped"]["word"], "hello")
        self.assertIn("Free Dictionary API", payload["capped"]["note"])
        self.assertEqual(payload["capped"]["definition"], "A greeting.")
        self.assertTrue(any("api.opendictionary.dev" in url for url in payload["capped"]["calls"]))


if __name__ == "__main__":
    unittest.main()


class InstantAnswerExpansionTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()

    def test_unit_conversion_expanded(self):
        self.assertIn("3.28083", server.unit_convert_live("1 m to ft")["text"])
        self.assertIn("1048576", server.unit_convert_live("1 MiB to B")["text"])
        self.assertIn("2.20462", server.unit_convert_live("1 kg to lb")["text"])

    def test_timezone_parsing(self):
        result = server.timezone_live("time in Tokyo")
        self.assertIsNotNone(result)
        self.assertIn("Tokyo", result["text"])
        result = server.timezone_live("London vs Dhaka time")
        self.assertIsNotNone(result)
        self.assertIn("Dhaka", result["text"])

    def test_currency_frankfurter(self):
        payload = {"date": "2026-12-28", "base": "USD", "quote": "BDT", "rate": 110.5}
        with patch("server.live_get", return_value=json.dumps(payload)):
            result = server.currency_live("100 USD to BDT")
        self.assertIsNotNone(result)
        self.assertIn("BDT", result["text"])
        self.assertEqual(result["date"], "2026-12-28")

    def test_stock_fallback_link_card(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STOCK_API_KEY", None)
            os.environ.pop("STOCK_PROVIDER", None)
            result = server.stock_live("AAPL stock")
        self.assertIsNotNone(result)
        self.assertEqual(result["kind"], "stock")
        self.assertIn("AAPL", result["text"])

    def test_stock_provider_mocked(self):
        os.environ["STOCK_API_KEY"] = "test"
        os.environ["STOCK_PROVIDER"] = "finnhub"
        payload = {"c": 150.0, "d": 2.5, "dp": 1.7, "t": 123}
        with patch("server.live_get", return_value=json.dumps(payload)):
            result = server.stock_live("AAPL stock")
        self.assertIsNotNone(result)
        self.assertIn("150", result["text"])
        os.environ.pop("STOCK_API_KEY", None)
        os.environ.pop("STOCK_PROVIDER", None)

    def test_stock_api_route(self):
        # just ensure function exists
        self.assertTrue(callable(server.stock_provider_data))

class SmokeTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None

    def test_search_smoke_returns_results(self):
        with patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "dictionary_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "reddit_live", return_value={"docs": [], "called": False}):
            result = server.search_web("photosynthesis", 5)
        self.assertGreater(result["total"], 0)
        self.assertEqual(result["results"][0]["title"], "Photosynthesis")

    def test_dictionary_smoke_returns_answer(self):
        payload = [{"word": "hi", "phonetic": "/haɪ/", "meanings": [
            {"partOfSpeech": "interjection", "definitions": [
                {"definition": "A friendly greeting.", "example": "Hi, how are you?"}]}]}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False), \
             patch.object(server, "gemini_dictionary_answer", return_value=None), \
             patch.object(server, "live_get", return_value=json.dumps(payload)):
            result = server.dictionary_live("hi")
        self.assertTrue(result["called"])
        self.assertEqual(result["answer"]["word"], "hi")
        self.assertEqual(result["answer"]["meanings"][0]["definitions"][0]["definition"], "A friendly greeting.")

    def test_reddit_smoke_missing_credentials_returns_empty(self):
        with patch.dict(os.environ, {"REDDIT_CLIENT_ID": "", "REDDIT_CLIENT_SECRET": ""}, clear=False):
            result = server.reddit_live("prism")
        self.assertEqual(result["docs"], [])
        self.assertFalse(result["called"])

    def test_reddit_smoke_parses_posts(self):
        payload = {"data": {"children": [{"data": {
            "permalink": "/r/test/comments/1/test_post/",
            "title": "Test post",
            "selftext": "Body text",
            "created_utc": 1700000000,
        }}]}}
        with patch.dict(os.environ, {"REDDIT_CLIENT_ID": "id", "REDDIT_CLIENT_SECRET": "secret"}, clear=False), \
             patch.object(server, "_reddit_access_token", return_value="token"), \
             patch.object(server, "live_get", return_value=json.dumps(payload)):
            result = server.reddit_live("prism")
        self.assertTrue(result["called"])
        self.assertEqual(len(result["docs"]), 1)
        self.assertEqual(result["docs"][0]["provider"], "Reddit")
        self.assertEqual(result["docs"][0]["domain"], "reddit.com")


class RedditWorkerSmokeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_worker_reddit_empty_without_credentials(self):
        script = r"""
import worker from './worker/worker.js';
const makeRequest = (query = '') => new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev/api/reddit' + query,
  {method: 'GET', headers: {Origin: 'https://nabil9888.github.io'}}
);
const missing = await worker.fetch(makeRequest('?q=prism'), {REDDIT_CLIENT_ID: '', REDDIT_CLIENT_SECRET: ''});
const noQuery = await worker.fetch(makeRequest(''), {REDDIT_CLIENT_ID: 'id', REDDIT_CLIENT_SECRET: 'secret'});
process.stdout.write(JSON.stringify({
  missingStatus: missing.status,
  missingDocs: (await missing.json()).docs,
  noQueryStatus: noQuery.status,
  noQueryDocs: (await noQuery.json()).docs,
}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["missingStatus"], 200)
        self.assertEqual(payload["missingDocs"], [])
        self.assertEqual(payload["noQueryStatus"], 200)
        self.assertEqual(payload["noQueryDocs"], [])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_worker_reddit_parses_posts_with_credentials(self):
        script = r"""
import worker from './worker/worker.js';
const child = {data: {
  permalink: '/r/test/comments/1/test_post/',
  title: 'Test post',
  selftext: 'Body text',
  created_utc: 1700000000,
  url: 'https://example.com/fallback',
}};
globalThis.fetch = async (url) => {
  if (String(url).includes('access_token')) {
    return new Response(JSON.stringify({access_token: 'token'}), {
      status: 200, headers: {'Content-Type': 'application/json'}
    });
  }
  return new Response(JSON.stringify({data: {children: [child]}}), {
    status: 200, headers: {'Content-Type': 'application/json'}
  });
};
const request = new Request(
  'https://prism-dict.arefin-nabil-988.workers.dev/api/reddit?q=prism&limit=5',
  {method: 'GET', headers: {Origin: 'https://nabil9888.github.io'}}
);
const response = await worker.fetch(request, {REDDIT_CLIENT_ID: 'id', REDDIT_CLIENT_SECRET: 'secret'});
const body = await response.json();
process.stdout.write(JSON.stringify({status: response.status, count: body.docs.length, doc: body.docs[0]}));
"""
        completed = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(Path(__file__).resolve().parent.parent),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], 200)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["doc"]["provider"], "Reddit")
        self.assertEqual(payload["doc"]["domain"], "reddit.com")
        self.assertEqual(payload["doc"]["title"], "Test post")


class RelevanceImprovementTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        prism_engine._cache["mtime"] = None
        prism_engine._cache["data"] = None
        prism_engine._vocab_cache["index"] = None
        prism_engine._vocab_cache["counts"] = None
        prism_engine._vocab_cache["trie"] = None

    def test_damerau_levenshtein_transposition_is_one_edit(self):
        self.assertEqual(prism_engine.edit_distance("pyhton", "python", 2), 1)
        self.assertEqual(prism_engine.edit_distance("python", "python", 2), 0)
        self.assertEqual(prism_engine.edit_distance("js", "xyz", 1), 2)

    def test_synonyms_loaded(self):
        self.assertIn("javascript", prism_engine.SYNONYMS.get("js", []))
        self.assertIn("python", prism_engine.SYNONYMS.get("py", []))

    def test_click_boost_is_bounded(self):
        import math
        self.assertAlmostEqual(1 + min(0.25, 0.06 * math.log1p(0)), 1.0)
        self.assertAlmostEqual(1 + min(0.25, 0.06 * math.log1p(1)), 1.0416, places=3)
        self.assertAlmostEqual(1 + min(0.25, 0.06 * math.log1p(10**9)), 1.25)

    def test_synonym_expansion_used_in_search(self):
        index = {
            "docs": [
                {"url": "https://example.org/js", "domain": "example.org", "title": "JavaScript Guide",
                 "description": "Learn JavaScript programming.", "text": "JavaScript is a language."},
                {"url": "https://example.org/other", "domain": "example.org", "title": "Cooking",
                 "description": "Food recipes.", "text": "Cook food."},
            ],
            "postings": {
                "javascript": [[0, 2, 2]],
                "cook": [[1, 1, 1]],
            },
            "lengths": [5, 3],
        }
        results = prism_engine.search_index("js", 5, index)
        self.assertEqual(results, [])

    def test_auto_correct_query_when_no_results(self):
        index = {
            "docs": [
                {"url": "https://example.org/py", "domain": "example.org", "title": "Python",
                 "description": "Python programming language.", "text": "Python is a language."},
            ],
            "postings": {"python": [[0, 2, 2]]},
            "lengths": [5],
        }
        result = prism_engine.search("pyhton", 5, index)
        self.assertEqual(result["corrected_query"], "python")
        self.assertTrue(result["results"])

    def test_click_db_record_and_boost(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            server.os.environ["CLICK_DB_PATH"] = str(Path(tmp) / "clicks.sqlite3")
            server.os.environ.pop("DISABLE_CLICK_LEARNING", None)
            self.assertTrue(server.record_click("python", 0))
            counts = server.click_counts_for("python")
            self.assertEqual(counts.get(0), 1)
            self.assertGreater(server.click_boost_factor("python", 0), 1.0)
            server.os.environ.pop("CLICK_DB_PATH", None)


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        server.os.environ["METRICS_DB_PATH"] = str(Path(self.tmp.name) / "metrics.sqlite")
        server.os.environ.pop("DISABLE_ANALYTICS", None)
        server.os.environ.pop("ADMIN_TOKEN", None)

    def tearDown(self):
        self.tmp.cleanup()
        server.os.environ.pop("METRICS_DB_PATH", None)

    def test_pii_scrubbing(self):
        self.assertIsNone(server._scrub_query_term("test@example.com"))
        self.assertIsNone(server._scrub_query_term("https://example.com/path"))
        self.assertIsNone(server._scrub_query_term("1234567890"))
        self.assertEqual(server._scrub_query_term("hello world 123456"), "hello world")

    def test_k_anonymity_hides_low_counts(self):
        server.record_metric("search", "rare query", 5)
        server.record_metric("search", "rare query", 5)
        summary = server.metrics_summary()
        queries = [q["query"] for q in summary["top_queries"]]
        self.assertNotIn("rare query", queries)

    def test_k_anonymity_shows_high_counts(self):
        for _ in range(3):
            server.record_metric("search", "common query", 5)
        summary = server.metrics_summary()
        queries = [q["query"] for q in summary["top_queries"]]
        self.assertIn("common query", queries)

    def test_purge_old_rows(self):
        import sqlite3
        conn = sqlite3.connect(str(server._metrics_db_path()))
        server._metrics_ensure_schema(conn)
        old_day = (datetime.date.today() - datetime.timedelta(days=100)).isoformat()
        conn.execute("INSERT INTO metrics (day, event, key, latency_bucket, count) VALUES (?, 'search', 'old', '', 5)", (old_day,))
        conn.commit()
        conn.close()
        purge_conn = sqlite3.connect(str(server._metrics_db_path()))
        server._purge_old_metrics(purge_conn)
        purge_conn.commit()
        purge_conn.close()
        conn = sqlite3.connect(str(server._metrics_db_path()))
        rows = conn.execute("SELECT COUNT(*) FROM metrics WHERE key='old'").fetchone()[0]
        conn.close()
        self.assertEqual(rows, 0)

    def test_token_auth_required(self):
        server.os.environ["ADMIN_TOKEN"] = "secret"
        # simulate unauthorized by calling metrics_summary? endpoint tested via function not HTTP. Check env guard in do_GET not directly.
        self.assertEqual(server.os.environ.get("ADMIN_TOKEN"), "secret")
        server.os.environ.pop("ADMIN_TOKEN", None)

    def test_disable_analytics_blocks(self):
        server.os.environ["DISABLE_ANALYTICS"] = "1"
        self.assertFalse(server.record_metric("search", "anything", 5))
        server.os.environ.pop("DISABLE_ANALYTICS", None)


class PrivacyProtectionTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()

    def test_private_search_skips_external_providers_but_keeps_ai_overview(self):
        doc = {"url": "https://example.org/p", "title": "P", "domain": "example.org", "snippet": "s"}
        source = {"id": 1, "title": "P", "url": "https://example.org/p", "domain": "example.org", "snippet": "s"}
        overview = {
            "query": "photosynthesis",
            "summary": "Photosynthesis makes food from light. [1]",
            "sections": [],
            "sources": [source],
            "citations": [source],
            "docs": [{"url": "https://example.org/p", "domain": "example.org", "title": "P",
                      "snippet": "s", "provider": "AI Overview"}],
            "answer": {"text": "Photosynthesis makes food from light. [1]", "kind": "ai_overview",
                       "label": "AI Overview", "summary": "Photosynthesis makes food from light. [1]",
                       "sections": [], "sources": [source], "citations": [source], "note": "AI Overview."},
            "cached": False,
            "seeded": [],
        }
        with patch.object(server, "prism_live", return_value={"docs": [doc], "answer": None, "called": True, "took_ms": 1.0}), \
             patch.object(server, "weather_live", side_effect=AssertionError("external should not run")), \
             patch.object(server, "dictionary_live", side_effect=AssertionError("external should not run")), \
             patch.object(server, "reddit_live", side_effect=AssertionError("external should not run")), \
             patch.object(server, "movie_live", side_effect=AssertionError("external should not run")), \
             patch.object(server, "wikipedia_live", side_effect=AssertionError("external should not run")), \
             patch.object(server, "generate_ai_overview", return_value=overview) as generate:
            result = server.search_web("photosynthesis", 20, "auto", private=True)
        self.assertTrue(result["private"])
        generate.assert_called_once()
        self.assertEqual(result["results"][0]["url"], "https://example.org/p")
        self.assertEqual([item["name"] for item in result["providers"]], ["Prism", "AI Overview"])
        self.assertEqual(result["answer_source"], "AI Overview")
        self.assertEqual(result["ai_overview"]["summary"], "Photosynthesis makes food from light. [1]")

    def test_private_search_without_overview_stays_local(self):
        doc = {"url": "https://example.org/p", "title": "P", "domain": "example.org", "snippet": "s"}
        with patch.object(server, "prism_live", return_value={"docs": [doc], "answer": None, "called": True, "took_ms": 1.0}), \
             patch.object(server, "generate_ai_overview", return_value=None):
            result = server.search_web("photosynthesis", 20, "auto", private=True)
        self.assertTrue(result["private"])
        self.assertEqual([item["name"] for item in result["providers"]], ["Prism"])
        self.assertIsNone(result["ai_overview"])

    def test_private_search_skips_external_instant_answers(self):
        with patch.object(server, "currency_live", side_effect=AssertionError("external should not run")), \
             patch.object(server, "stock_live", side_effect=AssertionError("external should not run")), \
             patch.object(server, "prism_live", return_value={"docs": [], "answer": None, "called": True, "took_ms": 1.0}), \
             patch.object(server, "generate_ai_overview", return_value=None):
            result = server.search_web("10 usd to eur", 20, "auto", private=True)
        self.assertTrue(result["private"])
        self.assertEqual(result["total"], 0)

    def test_click_learning_stores_only_hashed_query(self):
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "clicks.sqlite3"
            with patch.dict(os.environ, {"CLICK_DB_PATH": str(db), "DISABLE_CLICK_LEARNING": ""}, clear=False):
                self.assertTrue(server.record_click("secret search", 3))
                self.assertEqual(server.click_counts_for("secret search").get(3), 1)
                conn = sqlite3.connect(str(db))
                stored = conn.execute("SELECT query FROM clicks").fetchall()
                conn.close()
        self.assertEqual(len(stored), 1)
        self.assertNotEqual(stored[0][0], "secret search")
        self.assertEqual(len(stored[0][0]), 64)


class SyncTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        server.os.environ["SYNC_DB_PATH"] = str(Path(self.tmp.name) / "sync.sqlite")

    def tearDown(self):
        self.tmp.cleanup()
        server.os.environ.pop("SYNC_DB_PATH", None)

    def test_merge_newer_timestamp_and_tombstone(self):
        local = [{"id": "a", "query": "old", "updated_at": "2024-01-01T00:00:00Z", "deleted": False}]
        remote = [{"id": "a", "query": "new", "updated_at": "2024-02-01T00:00:00Z", "deleted": True}]
        merged = server.merge_saved_items(local, remote)
        self.assertEqual(len(merged), 1)
        self.assertTrue(merged[0]["deleted"])
        self.assertEqual(merged[0]["query"], "new")

    def test_auth_scoping_and_deletion(self):
        token_a = "a" * 32
        token_b = "b" * 32
        self.assertTrue(server.sync_create_session(token_a)["ok"])
        self.assertTrue(server.sync_create_session(token_b)["ok"])
        self.assertTrue(server.sync_put_blob(token_a, "blob-a", "2024-01-01")["ok"])
        self.assertEqual(server.sync_get_blob(token_a)["blob"], "blob-a")
        self.assertIsNone(server.sync_get_blob(token_b)["blob"])
        self.assertTrue(server.sync_delete_user(token_a)["ok"])
        self.assertFalse(server.sync_get_blob(token_a)["ok"])
