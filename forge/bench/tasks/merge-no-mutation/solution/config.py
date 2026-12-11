import copy


def merge(base: dict, override: dict) -> dict:
    """Return a new dict: base updated with override. Nested dicts are merged recursively."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result
