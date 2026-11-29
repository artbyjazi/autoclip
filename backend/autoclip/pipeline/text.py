"""Unicode-aware text comparison without changing alignment tokens."""

from __future__ import annotations

import unicodedata


def normalised_tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).casefold().replace("’", "'")
    parts: list[str] = []
    current: list[str] = []
    for char in text:
        category = unicodedata.category(char)[0]
        if category in {"L", "M", "N"} or char == "'":
            current.append(char)
        elif category == "C":
            # Joiners/format controls must not split Indic words.
            continue
        elif current:
            token = "".join(current).strip("'")
            if token:
                parts.append(token)
            current = []
    token = "".join(current).strip("'")
    if token:
        parts.append(token)
    return parts
