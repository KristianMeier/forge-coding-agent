import unittest

from intervals import merge_intervals


class IntervalsTest(unittest.TestCase):
    def test_sorted_overlap(self):
        self.assertEqual(merge_intervals([[1, 3], [2, 4], [5, 6]]), [[1, 4], [5, 6]])
