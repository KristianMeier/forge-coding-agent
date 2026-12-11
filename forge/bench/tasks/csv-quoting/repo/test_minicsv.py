import unittest

from minicsv import parse, parse_line


class MiniCsvTest(unittest.TestCase):
    def test_plain_fields(self):
        self.assertEqual(parse_line("a,b,c"), ["a", "b", "c"])

    def test_parse_skips_blank_lines(self):
        self.assertEqual(parse("a,b\n\nc,d\n"), [["a", "b"], ["c", "d"]])
