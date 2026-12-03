import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gui"))

import config_io as cio  # noqa: E402

SAMPLE = """# dau file
[GOOGLE_AI]
# ghi chu
model = gemini-3.5-transcribe  # model mac dinh
languages =
vocabulary = C#, F#

[OUTPUT]
mark_chunks = false
"""


class TestConfigIO(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = os.path.join(self.tmp.name, "config.txt")
        with open(self.p, "w", encoding="utf-8") as f:
            f.write(SAMPLE)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self):
        with open(self.p, encoding="utf-8") as f:
            return f.read()

    def test_hash_inside_value_is_not_a_comment(self):
        self.assertEqual(cio.get_value("GOOGLE_AI", "vocabulary", self.p), "C#, F#")
        self.assertEqual(cio.get_value("GOOGLE_AI", "model", self.p), "gemini-3.5-transcribe")

    def test_empty_value_written_without_breaking_line(self):
        cio.set_value("GOOGLE_AI", "languages", "vi-VN", self.p)
        self.assertIn("\nlanguages = vi-VN\nvocabulary = C#, F#\n", self.read())

    def test_keeps_inline_comment_and_adds_missing_key(self):
        cio.set_values({
            ("GOOGLE_AI", "model"): "gemini-3.8-flash",
            ("OUTPUT", "mark_chunks"): "true",
            ("OUTPUT", "key_moi"): 5,
            ("MUC_MOI", "x"): "y",
        }, self.p)
        t = self.read()
        self.assertIn("model = gemini-3.8-flash  # model mac dinh\n", t)
        self.assertIn("mark_chunks = true\nkey_moi = 5\n", t)
        self.assertTrue(t.endswith("\n[MUC_MOI]\nx = y\n"))
        self.assertIn("# ghi chu\n", t)

    def test_same_key_in_different_section(self):
        with open(self.p, "a", encoding="utf-8") as f:
            f.write("\n[GUI]\nlanguage = vi\n")
        cio.set_value("GUI", "language", "en", self.p)
        self.assertEqual(cio.get_value("GOOGLE_AI", "languages", self.p), "")
        self.assertEqual(cio.get_value("GUI", "language", self.p), "en")


if __name__ == "__main__":
    unittest.main()
