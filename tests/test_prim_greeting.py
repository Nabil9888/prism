import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import server


class PrimGreetingTests(unittest.TestCase):
    def test_hi_greeting(self):
        answer = server.gemini_prim_answer("hi")
        self.assertIsNotNone(answer)
        self.assertEqual(answer["text"], "Hi there, I am prim. What can I do for you?")


if __name__ == "__main__":
    unittest.main()
