"""Shared form-parsing helpers that collect human-readable errors."""
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from . import validators as v


def parse_decimal(raw, label, errs, *, min_=None, positive=False, max_=10**8):
    raw = (raw or "").strip()
    try:
        x = Decimal(raw)
        if not x.is_finite():
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        errs.append(f"{label}: enter a valid number.")
        return None
    if positive and x <= 0:
        errs.append(f"{label}: must be greater than zero.")
    elif min_ is not None and x < min_:
        errs.append(f"{label}: cannot be negative.")
    elif x > max_:
        errs.append(f"{label}: value too large.")
    return x


def parse_date_field(raw, label, errs, allow_future=False, required=True):
    if not (raw or "").strip() and not required:
        return None
    d = v.parse_date(raw)
    if not d:
        errs.append(f"{label}: enter a valid date.")
    elif not allow_future and d > timezone.localdate():
        errs.append(f"{label}: cannot be in the future.")
    return d
