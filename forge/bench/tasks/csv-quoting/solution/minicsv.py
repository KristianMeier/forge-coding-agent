def parse_line(line: str) -> list[str]:
    """Split one CSV line into fields (RFC 4180 quoting, single line)."""
    line = line.rstrip("\r\n")
    fields, cur, quoted, i = [], [], False, 0
    while i < len(line):
        ch = line[i]
        if quoted:
            if ch == '"':
                if i + 1 < len(line) and line[i + 1] == '"':
                    cur.append('"')
                    i += 1
                else:
                    quoted = False
            else:
                cur.append(ch)
        elif ch == '"':
            quoted = True
        elif ch == ",":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    fields.append("".join(cur))
    return fields


def parse(text: str) -> list[list[str]]:
    return [parse_line(line) for line in text.splitlines() if line]
