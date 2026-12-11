def merge(base: dict, override: dict) -> dict:
    """Return base updated with override. Nested dicts are merged recursively."""
    result = base
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            merge(result[key], value)
        else:
            result[key] = value
    return result
