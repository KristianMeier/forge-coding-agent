import unittest

import retry


class RetryModuleTest(unittest.TestCase):
    def test_has_docstring(self):
        self.assertIn("Decorator", retry.retry.__doc__)
