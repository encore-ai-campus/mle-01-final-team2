"""Conservative, review-only semantic hints for Korean condition text."""
from __future__ import annotations

import re


_OR = re.compile(r"(?:또는|혹은|둘\s*중\s*하나|중\s*하나|\bOR\b)", re.IGNORECASE)
_AND = re.compile(r"(?:모두\s*(?:충족|만족)|각각\s*충족|동시에\s*충족|이면서|\bAND\b)", re.IGNORECASE)


def explicit_relation(text: str) -> str | None:
    """Return a relation only when the text contains one unambiguous connector.

    A hint never approves a condition or authorizes execution. Mixed connector
    evidence remains unresolved.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    has_or = bool(_OR.search(text))
    has_and = bool(_AND.search(text))
    if has_or == has_and:
        return None
    return "OR" if has_or else "AND"
