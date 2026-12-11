def merge_intervals(intervals):
    """Merge overlapping [start, end] intervals. Touching intervals ([1, 2] and [2, 3]) are merged
    too. Returns a new list sorted by start; the input is not modified."""
    result = []
    for start, end in sorted(intervals, key=lambda iv: (iv[0], iv[1])):
        if result and start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result
