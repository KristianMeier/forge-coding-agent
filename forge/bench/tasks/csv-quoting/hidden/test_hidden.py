import unittest

from minicsv import parse, parse_line


class HiddenCsvTest(unittest.TestCase):
    def test_quoted_comma(self):
        self.assertEqual(parse_line('a,"b,c",d'), ["a", "b,c", "d"])

    def test_escaped_quotes(self):
        self.assertEqual(parse_line('"say ""hi""",x'), ['say "hi"', "x"])

    def test_empty_fields(self):
        self.assertEqual(parse_line("a,,b"), ["a", "", "b"])
        self.assertEqual(parse_line('"",x'), ["", "x"])
        self.assertEqual(parse_line("a,"), ["a", ""])

    def test_line_ending_stripped(self):
        self.assertEqual(parse_line('1,"two"\r\n'), ["1", "two"])

    def test_parse_uses_quoting(self):
        self.assertEqual(parse('name,city\n"Doe, Jane","Oslo"\n'),
                         [["name", "city"], ["Doe, Jane", "Oslo"]])
