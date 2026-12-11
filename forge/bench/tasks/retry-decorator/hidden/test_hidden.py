import unittest

from retry import retry


class Flaky:
    def __init__(self, failures, exc=OSError):
        self.failures, self.exc, self.calls = failures, exc, 0

    def __call__(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc(f"fail {self.calls}")
        return "ok"


class HiddenRetryTest(unittest.TestCase):
    def test_succeeds_after_failures(self):
        f = Flaky(2)
        self.assertEqual(retry(times=3, sleep=lambda s: None)(f)(), "ok")
        self.assertEqual(f.calls, 3)

    def test_reraises_last_exception(self):
        f = Flaky(5)
        with self.assertRaises(OSError) as cm:
            retry(times=3, sleep=lambda s: None)(f)()
        self.assertEqual(str(cm.exception), "fail 3")
        self.assertEqual(f.calls, 3)

    def test_unlisted_exception_is_immediate(self):
        f = Flaky(5, exc=KeyError)
        with self.assertRaises(KeyError):
            retry(times=3, exceptions=(OSError,), sleep=lambda s: None)(f)()
        self.assertEqual(f.calls, 1)

    def test_sleeps_between_attempts(self):
        slept = []
        retry(times=4, delay=0.5, sleep=slept.append)(Flaky(3))()
        self.assertEqual(slept, [0.5, 0.5, 0.5])

    def test_times_validated(self):
        with self.assertRaises(ValueError):
            retry(times=0)

    def test_wraps(self):
        @retry(sleep=lambda s: None)
        def hello():
            """greets"""
            return "hi"

        self.assertEqual((hello.__name__, hello.__doc__, hello()), ("hello", "greets", "hi"))

    def test_arguments_passed_through(self):
        @retry(sleep=lambda s: None)
        def add(a, b=0):
            return a + b

        self.assertEqual(add(2, b=3), 5)
