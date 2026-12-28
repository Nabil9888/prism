import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
I18N_DIR = os.path.join(ROOT, "i18n")

class I18nTests(unittest.TestCase):
    def test_locale_files_valid(self):
        files = [f for f in os.listdir(I18N_DIR) if f.endswith(".json")]
        self.assertTrue(files)
        with open(os.path.join(I18N_DIR, "en.json"), encoding="utf-8") as f:
            en = json.load(f)
        en_keys = set(en.get("strings", {}).keys())
        for filename in files:
            path = os.path.join(I18N_DIR, filename)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.assertIn("lang", data)
            self.assertIn("dir", data)
            self.assertIn(data["dir"], ("ltr", "rtl"))
            self.assertIn("nativeName", data)
            self.assertIn("strings", data)
            missing = en_keys - set(data["strings"].keys())
            self.assertEqual(missing, set(), f"{filename} missing keys: {missing}")

if __name__ == "__main__":
    unittest.main()