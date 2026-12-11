import unittest

from weather.report import format_reading, summary
from weather.units import c_to_f


class HiddenWeatherTest(unittest.TestCase):
    def test_conversion(self):
        self.assertAlmostEqual(c_to_f(100), 212)
        self.assertAlmostEqual(c_to_f(-40), -40)

    def test_format(self):
        self.assertEqual(format_reading("Oslo", 20), "Oslo: 20.0°C / 68.0°F")
        self.assertEqual(format_reading("Pole", -40), "Pole: -40.0°C / -40.0°F")
        self.assertEqual(format_reading("Body", 36.6), "Body: 36.6°C / 97.9°F")

    def test_summary(self):
        self.assertEqual(summary({"Oslo": 0}), "Oslo: 0.0°C / 32.0°F")
