from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any


DEFAULT_UNIT_AMOUNT = 101_000


def integer_amount(value: Any, default: int = 0) -> int:
    """Return a non-negative whole-soum amount without binary-float arithmetic."""
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
            return default
    except (InvalidOperation, TypeError, ValueError):
        return default
    return int(amount)


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = value.replace("ʻ", "'").replace("‘", "'").replace("’", "'")
    return re.sub(r"[^a-z0-9]+", " ", value).strip()
