"""Conservative employer-name normalization helpers."""

import re

_WS_RE = re.compile(r"\s+")


def normalize_employer_name(company: str | None) -> str | None:
    """Conservatively clean whitespace/trailing punctuation without merging companies."""
    if not company:
        return None
    cleaned = _WS_RE.sub(" ", company.strip()).rstrip("., ")
    return cleaned if cleaned else None
