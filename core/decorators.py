from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def role_required(*codes):
    """Backend RBAC: authenticated + active + role in codes, else 403."""
    def deco(view):
        @wraps(view)
        def wrapper(request, *a, **kw):
            u = request.user
            if not u.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not u.is_active or u.role_code not in codes:
                raise PermissionDenied
            return view(request, *a, **kw)
        return wrapper
    return deco


owner_required = role_required("owner")
technician_required = role_required("technician")
customer_required = role_required("customer")
