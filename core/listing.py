"""Reusable list-page helper: search, filters, sorting, date range, pagination."""
from types import SimpleNamespace

from django.core.paginator import Paginator
from django.db.models import Q

from .validators import parse_date


def build_listing(request, qs, *, search_fields=(), sort_map=None, default_sort="-pk",
                  filters=None, date_field=None, date_is_datetime=False, per_page=10):
    """
    filters: list of dicts {name, label, field, choices=[(value,label)], cast=None}
    sort_map: {"key": "orm_field"}
    """
    g = request.GET
    q = g.get("q", "").strip()
    if q and search_fields:
        cond = Q()
        for f in search_fields:
            cond |= Q(**{f"{f}__icontains": q})
        qs = qs.filter(cond)

    filter_defs = []
    for f in filters or []:
        val = g.get(f["name"], "")
        if val != "" and f.get("field"):
            cast = f.get("cast")
            try:
                qs = qs.filter(**{f["field"]: cast(val) if cast else val})
            except (ValueError, TypeError):
                pass
        filter_defs.append({**f, "value": val})

    date_from = parse_date(g.get("date_from")) if date_field else None
    date_to = parse_date(g.get("date_to")) if date_field else None
    if date_field:
        suffix = "__date" if date_is_datetime else ""
        if date_from:
            qs = qs.filter(**{f"{date_field}{suffix}__gte": date_from})
        if date_to:
            qs = qs.filter(**{f"{date_field}{suffix}__lte": date_to})

    sort, direction = g.get("sort", ""), g.get("dir", "asc")
    sort_map = sort_map or {}
    if sort in sort_map:
        order = sort_map[sort]
        qs = qs.order_by(("-" if direction == "desc" else "") + order, "pk")
    else:
        sort, direction = "", "asc"
        qs = qs.order_by(default_sort)

    page_obj = Paginator(qs, per_page).get_page(g.get("page"))
    params = g.copy()
    params.pop("page", None)
    return SimpleNamespace(
        page_obj=page_obj, q=q, sort=sort, dir=direction, filters=filter_defs,
        has_dates=bool(date_field), date_from=g.get("date_from", ""), date_to=g.get("date_to", ""),
        querystring=params.urlencode(), total=page_obj.paginator.count,
        has_filters=bool(q or date_from or date_to or any(f["value"] != "" for f in filter_defs)),
    )
