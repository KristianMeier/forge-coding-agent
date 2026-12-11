import unittest
from datetime import date

from dates import days_between


class HiddenDatesTest(unittest.TestCase):
    def test_inclusive(self):
        self.assertEqual(days_between(date(2024, 1, 1), date(2024, 1, 1), inclusive=True), 1)
        self.assertEqual(days_between(date(2024, 1, 1), date(2024, 1, 31), inclusive=True), 31)

    def test_default_unchanged(self):
        self.assertEqual(days_between(date(2024, 1, 1), date(2024, 1, 1)), 0)

    def test_leap_year(self):
        self.assertEqual(days_between(date(2024, 2, 1), date(2024, 3, 1)), 29)

    def test_end_before_start(self):
        with self.assertRaises(ValueError) as cm:
            days_between(date(2024, 5, 2), date(2024, 5, 1))
        self.assertIn("2024-05-02", str(cm.exception))
        self.assertIn("2024-05-01", str(cm.exception))

    def test_inclusive_is_keyword(self):
        self.assertEqual(days_between(start=date(2023, 12, 31), end=date(2024, 1, 1), inclusive=True), 2)
