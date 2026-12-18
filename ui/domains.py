"""UI_DOMAIN holds one or more hostnames; the first is the primary."""


def parse(raw: str) -> list[str]:
    """Comma-split, trimmed, empties dropped, deduped in order."""
    return list(dict.fromkeys(d.strip() for d in (raw or "").split(",") if d.strip()))


def host_of(header: str | None) -> str:
    """Hostname of a Host header: port stripped, lowercased."""
    h = (header or "").strip().lower()
    return h[:h.find("]") + 1] if h.startswith("[") and "]" in h else h.split(":")[0]


def pick(header: str | None, domains: list[str]) -> str:
    """The Host if it is a listed domain, else the primary ('' for no domains)."""
    h = host_of(header)
    return h if h and h in (d.lower() for d in domains) else (domains[0] if domains else "")
