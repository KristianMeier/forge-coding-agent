import unittest

from textutil import slugify


class HiddenSlugifyTest(unittest.TestCase):
    def test_accents_are_transliterated(self):
        self.assertEqual(slugify("Crème brûlée -- recipe"), "creme-brulee-recipe")
        self.assertEqual(slugify("naïve café"), "naive-cafe")

    def test_separators_collapse(self):
        self.assertEqual(slugify("  Multiple   spaces, and -- dashes! "), "multiple-spaces-and-dashes")

    def test_empty_and_symbols(self):
        self.assertEqual(slugify(""), "")
        self.assertEqual(slugify("!!!"), "")

    def test_digits_kept(self):
        self.assertEqual(slugify("Top 10 Tips (2024)"), "top-10-tips-2024")
