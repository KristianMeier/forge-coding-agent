import unittest
from datetime import date

from dates import days_between


class DatesTest(unittest.TestCase):
    def test_january(self):
        self.assertEqual(days_between(date(2024, 1, 1), date(2024, 1, 31)), 30)
