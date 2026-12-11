from .units import c_to_f


def format_reading(city: str, celsius: float) -> str:
    """e.g. 'Oslo: 20.0°C / 68.0°F'"""
    return f"{city}: {celsius}°C / {int(c_to_f(celsius))}°F"


def summary(readings: dict[str, float]) -> str:
    return "\n".join(format_reading(city, t) for city, t in readings.items())
