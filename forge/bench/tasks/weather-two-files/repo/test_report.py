import unittest

from weather.report import summary


class ReportTest(unittest.TestCase):
    def test_one_line_per_city(self):
        out = summary({"Oslo": 20, "Rome": 30})
        self.assertEqual(len(out.splitlines()), 2)
        self.assertTrue(out.startswith("Oslo: "))
