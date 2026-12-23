from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import render

from accounts.models import User
from billing.models import Payment
from core.decorators import owner_required
from core.models import BusinessProfile
from customers.models import Customer
from inventory.models import StockTransaction
from masters.models import Product, ProductCategory, Supplier
from service.models import ServiceRequest

from . import exports
from .registry import GROUPS, REGISTRY, Filters

STATUS_CHOICES = {"customer_list": [("active", "Active"), ("inactive", "Inactive")], "stock_movement": list(StockTransaction.TYPES), "service_requests": list(ServiceRequest.STATUS)}


@owner_required
def index(request):
    groups = [(g, [r for r in REGISTRY.values() if r.group == g]) for g in GROUPS]
    return render(request, "reports/index.html", {"groups": groups, "total": len(REGISTRY)})


def _get(key):
    r = REGISTRY.get(key)
    if not r:
        raise Http404
    return r


@owner_required
def run(request, key):
    rep = _get(key)
    f = Filters(request.GET)
    res = rep.func(f)
    page = Paginator(res["rows"], 50).get_page(request.GET.get("page"))
    cols = res["columns"]
    params = request.GET.copy(); params.pop("page", None)
    ctx = {"rep": rep, "f": f, "g": request.GET, "columns": cols, "rows": exports.display_rows(cols, page.object_list), "page": page, "count": len(res["rows"]), "note": res["note"], "qs": params.urlencode(),
           "totals": [exports.fmt(v, cols[i][1]) if i else v for i, v in enumerate(res["totals"])] if res["totals"] else None, "numeric": [k in ("money", "num", "int") for _, k in cols],
           "customers": Customer.objects.order_by("name"), "technicians": User.objects.filter(role__code="technician").select_related("profile").order_by("profile__full_name"),
           "products": Product.objects.order_by("code"), "categories": ProductCategory.objects.order_by("name"), "suppliers": Supplier.objects.order_by("name"),
           "status_choices": STATUS_CHOICES.get(key, []), "methods": Payment.METHODS}
    return render(request, "reports/run.html", ctx)


@owner_required
def export(request, key, fmt):
    rep = _get(key)
    f = Filters(request.GET)
    res = rep.func(f)
    biz = BusinessProfile.get()
    if fmt == "pdf":
        data, ctype, ext = exports.to_pdf(rep, res, f.describe(), biz), "application/pdf", "pdf"
    elif fmt == "xlsx":
        data, ctype, ext = exports.to_xlsx(rep, res, f.describe(), biz), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    else:
        raise Http404
    resp = HttpResponse(data, content_type=ctype)
    resp["Content-Disposition"] = f'attachment; filename="{key}.{ext}"'
    return resp
