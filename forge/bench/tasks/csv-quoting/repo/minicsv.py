def parse_line(line: str) -> list[str]:
    """Split one CSV line into fields."""
    return line.rstrip("\r\n").split(",")


def parse(text: str) -> list[list[str]]:
    return [parse_line(line) for line in text.splitlines() if line]
