import unittest

from lru import LRUCache


class HiddenLRUTest(unittest.TestCase):
    def test_get_marks_key_as_used(self):
        c = LRUCache(2)
        c.put("a", 1)
        c.put("b", 2)
        self.assertEqual(c.get("a"), 1)
        c.put("c", 3)
        self.assertIn("a", c)
        self.assertNotIn("b", c)
        self.assertEqual(c.get("c"), 3)

    def test_put_existing_key_marks_it_used(self):
        c = LRUCache(2)
        c.put("a", 1)
        c.put("b", 2)
        c.put("a", 10)
        c.put("c", 3)
        self.assertEqual(c.get("a"), 10)
        self.assertNotIn("b", c)

    def test_newest_key_survives(self):
        c = LRUCache(1)
        c.put("a", 1)
        c.put("b", 2)
        self.assertEqual(c.get("b"), 2)
        self.assertNotIn("a", c)

    def test_missing_key_default(self):
        self.assertEqual(LRUCache(1).get("x", "d"), "d")
