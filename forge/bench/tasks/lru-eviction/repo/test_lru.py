import unittest

from lru import LRUCache


class LRUTest(unittest.TestCase):
    def test_capacity_must_be_positive(self):
        with self.assertRaises(ValueError):
            LRUCache(0)

    def test_len_never_exceeds_capacity(self):
        c = LRUCache(2)
        for i in range(5):
            c.put(i, i)
        self.assertEqual(len(c), 2)
