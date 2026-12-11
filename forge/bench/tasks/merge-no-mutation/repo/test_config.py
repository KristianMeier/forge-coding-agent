import unittest

from config import merge


class MergeTest(unittest.TestCase):
    def test_deep_merge(self):
        base = {"db": {"host": "localhost", "port": 5432}, "debug": False}
        override = {"db": {"port": 6543}, "debug": True}
        self.assertEqual(merge(base, override),
                         {"db": {"host": "localhost", "port": 6543}, "debug": True})
