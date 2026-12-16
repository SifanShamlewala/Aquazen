"""Single entry point for writing audit entries."""
SENSITIVE = ("password", "otp", "token", "secret", "card", "cvv")


def _clean(values):
    if not isinstance(values, dict):
        return values
    return {k: ("***" if any(s in k.lower() for s in SENSITIVE) else (v if isinstance(v, (int, float, bool, type(None), str, list, dict)) else str(v)))
            for k, v in values.items()}


def client_ip(request):
    if request is None:
        return None
    fwd = request.META.get("HTTP_X_FORWARDED_FOR")
    return (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR")) or None


def log(module, action, *, request=None, user=None, record_ref="", previous=None, updated=None, remarks=""):
    from .models import AuditLog
    user = user or (getattr(request, "user", None) if request is not None else None)
    if user is not None and not getattr(user, "is_authenticated", False):
        user = None
    return AuditLog.objects.create(
        user=user, username=getattr(user, "username", "") or "", role=getattr(user, "role_code", "") or "",
        module=module, action=action, record_ref=str(record_ref or ""),
        previous_values=_clean(previous), updated_values=_clean(updated),
        ip_address=client_ip(request), remarks=remarks[:300])
