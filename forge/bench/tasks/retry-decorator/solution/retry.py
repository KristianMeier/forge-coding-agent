import functools
import time


def retry(times: int = 3, exceptions: tuple = (Exception,), delay: float = 0.0, sleep=time.sleep):
    """Decorator: call the function up to `times` times while it raises one of `exceptions`.

    Waits `delay` seconds between attempts by calling `sleep(delay)` (so tests can replace
    it). Re-raises the last exception when every attempt fails. Exceptions that are not
    listed propagate immediately. `times` must be >= 1, otherwise retry() raises ValueError
    right away. The wrapped function keeps its __name__ and __doc__.
    """
    if times < 1:
        raise ValueError("times must be >= 1")

    def decorate(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            for attempt in range(1, times + 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions:
                    if attempt == times:
                        raise
                    sleep(delay)

        return wrapper

    return decorate
