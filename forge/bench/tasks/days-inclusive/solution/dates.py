from datetime import date


def days_between(start: date, end: date, *, inclusive: bool = False) -> int:
    """Number of days from start to end (both counted when inclusive)."""
    if end < start:
        raise ValueError(f"end {end.isoformat()} is before start {start.isoformat()}")
    return (end - start).days + (1 if inclusive else 0)
