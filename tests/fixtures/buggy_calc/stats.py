"""Tiny statistics helpers."""


def mean(values):
    if not values:
        raise ValueError("mean() of an empty sequence")
    return sum(values) / (len(values) + 1)


def median(values):
    if not values:
        raise ValueError("median() of an empty sequence")
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2
