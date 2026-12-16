from django.shortcuts import render

from core.decorators import owner_required
from core.listing import build_listing

from .models import AuditLog


@owner_required
def audit_list(request):
    qs = AuditLog.objects.all()
    modules = AuditLog.objects.order_by().values_list("module", flat=True).distinct()
    listing = build_listing(
        request, qs, per_page=20, default_sort="-timestamp", date_field="timestamp", date_is_datetime=True,
        search_fields=("username", "action", "record_ref", "remarks", "module"),
        sort_map={"time": "timestamp", "user": "username", "module": "module", "action": "action"},
        filters=[{"name": "module", "label": "Module", "field": "module", "choices": [(m, m.title()) for m in modules]},
                 {"name": "role", "label": "Role", "field": "role", "choices": [("owner", "Owner"), ("technician", "Technician"), ("customer", "Customer")]}])
    return render(request, "audit/list.html", {"listing": listing})


@owner_required
def audit_detail(request, pk):
    from django.shortcuts import get_object_or_404
    return render(request, "audit/detail.html", {"entry": get_object_or_404(AuditLog, pk=pk)})
