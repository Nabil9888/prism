import json
import unittest
from unittest.mock import patch

import crawler
import indexer
import page_parser
import prism_engine
import server
import stemmer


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

    def test_frontier_and_throttler(self):
        frontier = crawler.URLFrontier(max_pages=2)
        self.assertTrue(frontier.push("https://a.example/1", 1, 1))
        self.assertTrue(frontier.push("https://a.example/2", 0, 0))
        self.assertFalse(frontier.push("https://a.example/3", 0, 0))
        self.assertFalse(frontier.push("https://a.example/1", 0, 0))
        self.assertEqual(frontier.pop(), (0, "https://a.example/2"))
        frontier.done()
        self.assertEqual(frontier.pop(), (1, "https://a.example/1"))
        frontier.done()
        self.assertIsNone(frontier.pop())
        throttler = crawler.HostThrottler(delay=0.0)
        throttler.wait("example.org")
        throttler.penalize("example.org", 0.01)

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
        self.assertEqual(result["results"][0]["provider"], "Prism Index")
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
        self.assertEqual(result["suggestion"], "photosynthesis")
        numeric = prism_engine.search("laptop 50000", 5, index=index)
        self.assertEqual(numeric["results"], [])
        self.assertEqual(numeric["suggestion"], None)

    def test_shipped_index_answers_common_queries(self):
        index = prism_engine.load_index()
        self.assertIsNotNone(index)
        self.assertEqual(index["name"], "Prism Index")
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
        with patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}):
            result = server.search_web("photosynthesis", 5)
        self.assertGreater(result["total"], 0)
        self.assertEqual(result["results"][0]["provider"], "Prism Index")
        self.assertIn("snippet", result["results"][0])
        self.assertEqual(result["answer_source"], "Prism Index")
        self.assertEqual(result["providers"][0]["name"], "Prism Index")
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
             patch.object(server, "weather_live", return_value={"docs": [], "answer": None, "called": False}):
            result = server.search_web("photosynthesis")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["errors"][0]["provider"], "prism")
        self.assertEqual(result["providers"][0]["name"], "Prism Index")
        self.assertEqual(result["providers"][0]["status"], "error")
        self.assertIsNone(result["answer"])
        self.assertIsNone(result["answer_source"])

    def test_weather_answer_uses_only_weather_results(self):
        rain = server.live_doc("https://wttr.in/Paris", "Current weather in Paris", "Rain, 10°C.", "", "wttr.in")
        answer = {"text": "Right now in Paris: light rain, 10°C.",
                  "citations": [{"title": "wttr.in", "url": rain["url"], "domain": "wttr.in"}],
                  "kind": "weather", "label": "Live weather", "note": "Check local warnings."}
        with patch.object(server, "weather_live", return_value={"docs": [rain], "answer": answer, "called": True}):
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


if __name__ == "__main__":
    unittest.main()
