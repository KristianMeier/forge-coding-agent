import time


def retry(times: int = 3, exceptions: tuple = (Exception,), delay: float = 0.0, sleep=time.sleep):
    """Decorator: call the function up to `times` times while it raises one of `exceptions`.

    Waits `delay` seconds between attempts by calling `sleep(delay)` (so tests can replace
    it). Re-raises the last exception when every attempt fails. Exceptions that are not
    listed propagate immediately. `times` must be >= 1, otherwise retry() raises ValueError
    right away. The wrapped function keeps its __name__ and __doc__.
    """
    raise NotImplementedError
