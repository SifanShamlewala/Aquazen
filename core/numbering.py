"""Transaction numbering (PDF section 27). Concurrency-safe via an atomic counter row."""
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import BusinessProfile, NumberSequence

# key -> (prefix, includes_year)
FORMATS = {
    "customer": ("CUS", True),
    "technician": ("TEC", True),
    "product": ("PRD", False),
    "ro_unit": ("AQU-UNIT", False),
    "purchase": ("PUR", True),
    "sale": ("SAL", True),
    "service_request": ("SR", True),
    "job": ("JOB", True),
    "warranty": ("WAR", True),
    "maintenance": ("MNT", True),
    "invoice": ("INV", True),
    "payment": ("PAY", True),
    "stock": ("STK", True),
    # supporting documents (same style)
    "receipt": ("RCT", True),
    "credit_note": ("CN", True),
    "supplier_payment": ("SPAY", True),
    "adjustment": ("ADJ", True),
    "completion_report": ("SCR", True),
    "quotation": ("QTN", True),
    "purchase_return": ("PRT", True),
}


def next_number(key, on_date=None):
    prefix, yearly = FORMATS[key]
    if key == "invoice":
        prefix = BusinessProfile.get().invoice_prefix or prefix
    year = (on_date or timezone.localdate()).year if yearly else 0
    with transaction.atomic():
        seq, _ = NumberSequence.objects.get_or_create(key=key, year=year)
        NumberSequence.objects.filter(pk=seq.pk).update(last_value=F("last_value") + 1)
        seq.refresh_from_db()
    return f"{prefix}-{year}-{seq.last_value:04d}" if yearly else f"{prefix}-{seq.last_value:04d}"
