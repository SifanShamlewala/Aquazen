"""Manual validation helpers (no Django Forms). Each returns an error string or ''."""
import re
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

MOBILE_RE = re.compile(r"^[6-9]\d{9}$")      # India, 10 digits
PIN_RE = re.compile(r"^\d{6}$")


def clean_str(v):
    return (v or "").strip()


def email_error(v, required=True):
    v = clean_str(v)
    if not v:
        return "Email is required." if required else ""
    try:
        validate_email(v)
    except ValidationError:
        return "Enter a valid email address."
    return ""


def mobile_error(v, required=True):
    v = clean_str(v)
    if not v:
        return "Mobile number is required." if required else ""
    return "" if MOBILE_RE.match(v) else "Enter a valid 10-digit Indian mobile number."


def pincode_error(v, required=True):
    v = clean_str(v)
    if not v:
        return "PIN code is required." if required else ""
    return "" if PIN_RE.match(v) else "PIN code must be 6 digits."


def required_error(v, label):
    return "" if clean_str(v) else f"{label} is required."


def password_errors(password, confirm=None):
    """Min 9 chars, letters and digits, must match confirm."""
    errs = []
    password = password or ""
    if len(password) < 9:
        errs.append("Password must be at least 9 characters.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        errs.append("Password must contain both letters and numbers.")
    if confirm is not None and password != confirm:
        errs.append("Password and Confirm Password do not match.")
    return errs


def parse_date(v):
    v = clean_str(v)
    for fmt in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
IMAGE_MIME = {"image/jpeg", "image/png", "image/webp"}


def upload_error(f, max_mb=5, allowed_ext=IMAGE_EXT, allowed_mime=IMAGE_MIME):
    """Validate type (extension + declared MIME + magic bytes) and size."""
    if not f:
        return ""
    name = f.name.lower()
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if ext not in allowed_ext:
        return "Unsupported file type. Allowed: " + ", ".join(sorted(allowed_ext))
    if f.size > max_mb * 1024 * 1024:
        return f"File too large (max {max_mb} MB)."
    if allowed_mime and f.content_type not in allowed_mime | {"application/pdf"}:
        return "Unsupported file content type."
    head = f.read(12)
    f.seek(0)
    magic_ok = head.startswith(b"\xff\xd8\xff") or head.startswith(b"\x89PNG") or (head[:4] == b"RIFF" and head[8:12] == b"WEBP") or head.startswith(b"%PDF")
    if not magic_ok:
        return "File content does not match an allowed type."
    return ""
