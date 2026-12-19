import json
import unittest
from unittest.mock import patch

import build_index
import prism_engine
import server


class SearchEngineTests(unittest.TestCase):
    def setUp(self):
        server.LIVE_CACHE.clear()

    def test_parse_bing_rss_extracts_live_results(self):
        xml = """<?xml version="1.0" encoding="utf-8" ?><rss version="2.0"><channel>
          <item><title>Example &amp; test</title><link>https://www.example.org/a</link>
          <description>Useful answer text.</description><pubDate>Sat, 19 Dec 2026 08:14:00 GMT</pubDate></item>
          <item><title>Second page</title><link>https://agency.gov/report</link>
          <description>Official report text.</description><pubDate>Fri, 18 Dec 2026 00:30:00 GMT</pubDate></item>
        </channel></rss>"""
        docs = server.parse_bing_rss(xml)
        self.assertEqual(len(docs), 2)
        self.assertEqual(docs[0]["domain"], "example.org")
        self.assertEqual(docs[0]["provider"], "Bing")
        self.assertEqual(docs[0]["published"], "2026-12-19")
        self.assertEqual(docs[1]["url"], "https://agency.gov/report")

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

    def test_search_web_returns_math_steps_without_web_sources(self):
        result = server.search_web("(2+3)^2")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["results"], [])
        self.assertEqual(result["answer_source"], "Local calculator")
        self.assertEqual(result["answer"]["text"], "The result is 25.")
        self.assertEqual([step["op"] for step in result["answer"]["steps"]], ["2 + 3 = 5", "5 ^ 2 = 25"])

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

    def test_math_syntax_error_does_not_contact_web_providers(self):
        with patch.object(server, "fetch_bing_live", side_effect=AssertionError("web search should not run")), \
             patch.object(server, "wikipedia_live", side_effect=AssertionError("web search should not run")), \
             patch.object(server, "prism_live", side_effect=AssertionError("web search should not run")), \
             patch.object(server, "weather_live", side_effect=AssertionError("web search should not run")):
            result = server.search_web("2(3+4")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["answer_source"], "Local calculator")
        self.assertIn("closing parenthesis is missing", result["answer"]["text"])

    def test_linear_equations_show_steps(self):
        result = server.calculator_live("2x + 3 = 7")
        self.assertEqual(result["text"], "The solution is x = 2.")
        self.assertEqual([step["op"] for step in result["steps"]], [
            "Move all terms to the left and simplify", "Add 4 to both sides", "Divide both sides by 2"
        ])
        self.assertEqual(result["steps"][-1]["after"], "x = 2")
        expanded = server.calculator_live("solve 3(x - 1) = 2x + 5")
        self.assertEqual(expanded["text"], "The solution is x = 8.")
        fraction = server.calculator_live("x/2 + 1 = 4")
        self.assertEqual(fraction["text"], "The solution is x = 6.")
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
        approximate = server.calculator_live("x^2 - 2 = 0")
        self.assertIn("approximately", approximate["text"])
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

    def test_search_web_returns_results_with_cited_answer(self):
        web = server.live_doc("https://web.example/a", "Web queryword", "Queryword is a term used in this example sentence.", "", "Bing")
        empty = {"docs": [], "answer": None, "called": False}
        with patch.object(server, "fetch_bing_live", return_value=[web]), \
             patch.object(server, "wikipedia_live", return_value=empty), \
             patch.object(server, "prism_live", return_value={"docs": [], "answer": None, "called": True}), \
             patch.object(server, "weather_live", return_value=empty):
            result = server.search_web("queryword")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["url"], "https://web.example/a")
        self.assertIsNotNone(result["answer"])
        self.assertEqual(result["answer"]["citations"][0]["url"], "https://web.example/a")
        self.assertEqual(result["providers"][0]["name"], "Bing")

    def test_search_web_reports_provider_failures_without_crashing(self):
        empty = {"docs": [], "answer": None, "called": False}
        with patch.object(server, "fetch_bing_live", side_effect=RuntimeError("offline")), \
             patch.object(server, "wikipedia_live", return_value=empty), \
             patch.object(server, "prism_live", return_value={"docs": [], "answer": None, "called": True}), \
             patch.object(server, "weather_live", return_value=empty):
            result = server.search_web("queryword")
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["errors"][0]["provider"], "bing")
        self.assertIsNone(result["answer"])

    def test_weather_answer_uses_only_weather_results(self):
        wrong = server.live_doc("https://weather.example/other-city", "Other city weather", "Wrong city forecast.", "", "Bing")
        rain = server.live_doc("https://wttr.in/Paris", "Current weather in Paris", "Rain, 10°C.", "", "wttr.in")
        answer = {"text": "Right now in Paris: light rain, 10°C.", "citations": [{"title": "wttr.in", "url": rain["url"], "domain": "wttr.in"}],
                  "kind": "weather", "label": "Live weather", "note": "Check local warnings."}
        with patch.object(server, "fetch_bing_live", return_value=[wrong]), \
             patch.object(server, "wikipedia_live", return_value={"docs": [], "answer": None, "called": False}), \
             patch.object(server, "prism_live", return_value={"docs": [], "answer": None, "called": True}), \
             patch.object(server, "weather_live", return_value={"docs": [rain], "answer": answer, "called": True}):
            result = server.search_web("weather in Paris")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["provider"], "wttr.in")
        self.assertEqual(result["answer_source"], "Live weather")

    def test_prism_index_crawls_extracts_and_ranks_pages(self):
        page = """<html><head><title>Prism Test Page - Wikipedia</title>
          <meta name="description" content="Prism test page is a sample document about testing search indexes.">
          </head><body><nav>Home About</nav><table><tr><td>Ignore this table</td></tr></table>
          <p>Prism test page is a sample document about testing search indexes. It describes how an inverted index ranks pages with BM25.</p>
          <p>Second paragraph has enough words to be collected by the crawler for indexing.</p>
          </body></html>"""
        doc = build_index.extract_doc(page, "https://example.org/prism")
        self.assertEqual(doc["title"], "Prism Test Page")
        self.assertIn("Prism test page is a sample document", doc["description"])
        self.assertNotIn("Ignore this table", doc["description"])
        postings, lengths = build_index.build_postings([doc])
        index = {"docs": [{key: value for key, value in doc.items() if key != "links"}],
                 "postings": postings, "lengths": lengths}
        results = prism_engine.search_index("prism test page", 5, index=index)
        self.assertEqual(results[0]["url"], "https://example.org/prism")
        self.assertEqual(results[0]["provider"], "Prism Index")
        answer = prism_engine.extractive_answer("prism test page", results)
        self.assertIsNotNone(answer)
        self.assertIn("Prism test page", answer["text"])
        self.assertEqual(answer["citations"][0]["url"], "https://example.org/prism")

    def test_prism_index_file_answers_common_queries(self):
        docs = prism_engine.search_index("photosynthesis", 5)
        self.assertTrue(docs)
        self.assertEqual(docs[0]["domain"], "en.wikipedia.org")
        self.assertEqual(docs[0]["provider"], "Prism Index")
        answer = prism_engine.extractive_answer("photosynthesis", docs)
        self.assertIn("Photosynthesis", answer["text"])
        self.assertEqual(prism_engine.search_index("best laptop under 50000", 5), [])

    def test_prism_live_is_used_by_search_web(self):
        index = prism_engine.load_index()
        self.assertIsNotNone(index)
        self.assertGreater(index["doc_count"], 100)
        server.LIVE_CACHE.clear()
        source = server.prism_live("photosynthesis")
        self.assertEqual(source["docs"][0]["provider"], "Prism Index")
        self.assertIn("Photosynthesis", source["answer"]["text"])
        empty = {"docs": [], "answer": None, "called": False}
        with patch.object(server, "fetch_bing_live", side_effect=RuntimeError("offline")), \
             patch.object(server, "wikipedia_live", return_value=empty), \
             patch.object(server, "weather_live", return_value=empty):
            result = server.search_web("photosynthesis")
        self.assertEqual(result["results"][0]["provider"], "Prism Index")
        self.assertEqual(result["answer_source"], "Prism Index")
        self.assertIn("Prism Index", [item["name"] for item in result["providers"]])


if __name__ == "__main__":
    unittest.main()
