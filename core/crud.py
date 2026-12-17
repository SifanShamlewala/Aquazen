"""Config-driven CRUD for master data: plain HTML forms, manual validation, audit, soft-deactivate (no hard delete)."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from audit import services as audit

from . import validators as v
from .decorators import owner_required
from .listing import build_listing
from .models import BusinessProfile


class F:
    """Field spec. kinds: text textarea email mobile pincode decimal int select fk multi image bool"""
    def __init__(self, name, label, kind="text", required=False, choices=None, queryset=None, help="", col="col-md-6",
                 maxlen=150, min=None, max=None, unique=False, edit_readonly=False, default=None, upper=False):
        self.name, self.label, self.kind, self.required, self.choices = name, label, kind, required, choices or []
        self.queryset, self.help, self.col, self.maxlen, self.min, self.max = queryset, help, col, maxlen, min, max
        self.unique, self.edit_readonly, self.default, self.upper = unique, edit_readonly, default, upper

    @property
    def html_type(self):
        return {"email": "email", "decimal": "number", "int": "number"}.get(self.kind, "text")

    @property
    def step(self):
        return "0.01" if self.kind == "decimal" else "1" if self.kind == "int" else ""


class Master:
    key = slug = model = title = plural = icon = ""
    fields, columns, search_fields, detail, select_related = [], [], (), [], ()
    sort_map, default_sort, status_field = {}, "-pk", "is_active"

    def filter_defs(self): return []
    def custom_filter(self, qs, request): return qs
    def validate_extra(self, cleaned, instance, errors): pass
    def before_create(self, cleaned): pass
    def after_save(self, obj, created, request, previous): pass
    def related(self, obj): return []
    def label(self, obj): return str(obj)
    def initial(self): return {}
    def queryset(self): return self.model.objects.select_related(*self.select_related)
    def can_toggle(self, obj): return True


# ------------------------------------------------------------------ helpers
def _blank(f):
    return f.default


def _serial(val):
    if val is None or isinstance(val, (int, float, bool, str)):
        return val
    return str(val)


def clean_form(master, post, files, instance=None):
    errors, cleaned = {}, {}
    biz = BusinessProfile.get()
    for f in master.fields:
        if instance and f.edit_readonly:
            continue
        name = f.name
        if f.kind == "bool":
            cleaned[name] = post.get(name) == "on"
            continue
        if f.kind == "multi":
            vals = post.getlist(name)
            allowed = {k for k, _ in f.choices}
            if f.required and not vals:
                errors[name] = f"{f.label} is required."
            cleaned[name] = ",".join(x for x in vals if x in allowed)
            continue
        if f.kind == "image":
            up = files.get(name)
            if up:
                e = v.upload_error(up, biz.upload_max_mb, {".jpg", ".jpeg", ".png", ".webp"}, {"image/jpeg", "image/png", "image/webp"})
                if e:
                    errors[name] = e
                else:
                    cleaned[name] = up
            continue
        raw = (post.get(name) or "").strip()
        if not raw:
            if f.required:
                errors[name] = f"{f.label} is required."
            cleaned[name] = None if f.kind in ("fk",) or (f.kind in ("decimal", "int") and f.default is None) else (f.default if f.default is not None else "")
            continue
        if f.kind in ("text", "textarea", "email", "mobile", "pincode"):
            if f.kind == "email":
                e = v.email_error(raw)
                raw = raw.lower()
            elif f.kind == "mobile":
                e = v.mobile_error(raw)
            elif f.kind == "pincode":
                e = v.pincode_error(raw)
            else:
                e = f"{f.label} is too long (max {f.maxlen})." if f.kind == "text" and len(raw) > f.maxlen else ""
            if e:
                errors[name] = e
            cleaned[name] = raw.upper() if f.upper else raw
        elif f.kind in ("decimal", "int"):
            try:
                num = Decimal(raw) if f.kind == "decimal" else int(raw)
                if f.kind == "decimal" and not num.is_finite():
                    raise InvalidOperation
                if f.min is not None and num < f.min:
                    errors[name] = f"{f.label} must be at least {f.min}."
                elif f.max is not None and num > f.max:
                    errors[name] = f"{f.label} must be at most {f.max}."
            except (InvalidOperation, ValueError):
                errors[name] = f"Enter a valid number for {f.label}."
                num = None
            cleaned[name] = num
        elif f.kind == "select":
            if raw not in dict(f.choices):
                errors[name] = f"Choose a valid {f.label}."
            cleaned[name] = raw
        elif f.kind == "fk":
            obj = f.queryset().filter(pk=raw).first() if raw.isdigit() else None
            cur = getattr(instance, name, None) if instance else None
            if obj is None and cur is not None and str(cur.pk) == raw:
                obj = cur  # keep currently-linked (possibly inactive) record
            if obj is None:
                errors[name] = f"Choose a valid {f.label}."
            cleaned[name] = obj
        if f.unique and not errors.get(name) and cleaned.get(name) not in (None, ""):
            lookup = f"{name}__iexact" if f.kind in ("text", "email") else name
            qs = master.model.objects.filter(**{lookup: cleaned[name]})
            if instance:
                qs = qs.exclude(pk=instance.pk)
            if qs.exists():
                errors[name] = f"{f.label} already exists."
    master.validate_extra(cleaned, instance, errors)
    return cleaned, errors


def _form_values(master, instance=None, post=None):
    if post is not None:
        vals = {}
        for f in master.fields:
            vals[f.name] = post.getlist(f.name) if f.kind == "multi" else post.get(f.name, "")
        return vals
    vals = {}
    for f in master.fields:
        if instance is None:
            d = master.initial().get(f.name, f.default)
            vals[f.name] = "on" if (f.kind == "bool" and d) else ("" if d is None else d) if f.kind != "multi" else []
            continue
        cur = getattr(instance, f.name, None)
        if f.kind == "fk":
            vals[f.name] = str(cur.pk) if cur else ""
        elif f.kind == "bool":
            vals[f.name] = "on" if cur else ""
        elif f.kind == "multi":
            vals[f.name] = [x for x in (cur or "").split(",") if x]
        elif f.kind == "image":
            vals[f.name] = cur.name if cur else ""
        elif cur is None:
            vals[f.name] = ""
        elif isinstance(cur, Decimal):
            vals[f.name] = f"{cur:.2f}" if f.kind == "decimal" else str(cur)
        else:
            vals[f.name] = cur
    return vals


def _field_ctx(master, values, errors, instance):
    out = []
    for f in master.fields:
        item = {"f": f, "value": values.get(f.name, ""), "error": errors.get(f.name), "readonly": bool(instance and f.edit_readonly)}
        if f.kind in ("select", "fk"):
            if f.kind == "select":
                opts = [("", "---------")] + [(k, t) for k, t in f.choices]
            else:
                objs = list(f.queryset())
                cur = getattr(instance, f.name, None) if instance else None
                if cur is not None and cur not in objs:
                    objs.append(cur)
                opts = [("", "---------")] + [(str(o.pk), str(o)) for o in objs]
            item["options"] = opts
        if f.kind == "multi":
            item["selected"] = values.get(f.name, [])
        out.append(item)
    return out


def _snapshot(master, obj):
    snap = {}
    for f in master.fields:
        if f.kind == "image":
            continue
        cur = getattr(obj, f.name, None)
        snap[f.name] = _serial(cur)
    return snap


def _get(obj, accessor):
    if callable(accessor):
        return accessor(obj)
    cur = obj
    for part in accessor.split("."):
        cur = getattr(cur, part, None)
        if cur is None:
            return None
    return cur


# ------------------------------------------------------------------ views
def make_views(m):
    def url(kind, *args):
        return reverse(f"masters:{m.key}_{kind}", args=args)

    @owner_required
    def list_view(request):
        qs = m.custom_filter(m.queryset(), request)
        listing = build_listing(request, qs, search_fields=m.search_fields, sort_map=m.sort_map, default_sort=m.default_sort,
                                filters=m.filter_defs() + [{"name": "status", "label": "Status", "field": m.status_field,
                                                            "cast": lambda x: x == "1", "choices": [("1", "Active"), ("0", "Inactive")]}])
        rows = []
        for o in listing.page_obj:
            rows.append({"obj": o, "cells": [(_get(o, c[2]), c[3] if len(c) > 3 else "text") for c in m.columns],
                         "active": getattr(o, m.status_field), "detail_url": url("detail", o.pk), "edit_url": url("edit", o.pk),
                         "toggle_url": url("toggle", o.pk), "label": m.label(o)})
        return render(request, "masters/list.html", {"m": m, "listing": listing, "rows": rows, "create_url": url("create")})

    def _form(request, instance=None):
        creating = instance is None
        errors = {}
        if request.method == "POST":
            cleaned, errors = clean_form(m, request.POST, request.FILES, instance)
            if not errors:
                with transaction.atomic():
                    previous = None if creating else _snapshot(m, instance)
                    if creating:
                        m.before_create(cleaned)
                        obj = m.model(**cleaned)
                    else:
                        obj = instance
                        for k, val in cleaned.items():
                            setattr(obj, k, val)
                    obj.save()
                    obj.refresh_from_db()  # normalise values (e.g. Decimal places) so audit diffs are real
                    updated = _snapshot(m, obj)
                    if creating:
                        audit.log(m.key, "created", request=request, record_ref=m.label(obj), updated=updated)
                    else:
                        diff_prev = {k: previous[k] for k in updated if previous.get(k) != updated[k]}
                        diff_new = {k: updated[k] for k in diff_prev}
                        if diff_prev:
                            audit.log(m.key, "updated", request=request, record_ref=m.label(obj), previous=diff_prev, updated=diff_new)
                    m.after_save(obj, creating, request, previous)
                messages.success(request, f"{m.title} {'created' if creating else 'updated'}.")
                return redirect(url("detail", obj.pk))
            values = _form_values(m, post=request.POST)
        else:
            values = _form_values(m, instance)
        return render(request, "masters/form.html", {"m": m, "fields": _field_ctx(m, values, errors, instance), "obj": instance,
                                                      "creating": creating, "list_url": url("list")})

    @owner_required
    def create_view(request):
        return _form(request)

    @owner_required
    def edit_view(request, pk):
        return _form(request, get_object_or_404(m.queryset(), pk=pk))

    @owner_required
    def detail_view(request, pk):
        obj = get_object_or_404(m.queryset(), pk=pk)
        rows = []
        for label, acc, *kind in m.detail:
            rows.append((label, _get(obj, acc), kind[0] if kind else "text"))
        return render(request, "masters/detail.html", {"m": m, "obj": obj, "rows": rows, "related": m.related(obj), "label": m.label(obj),
                      "active": getattr(obj, m.status_field), "edit_url": url("edit", obj.pk), "toggle_url": url("toggle", obj.pk), "list_url": url("list")})

    @owner_required
    @require_POST
    def toggle_view(request, pk):
        obj = get_object_or_404(m.queryset(), pk=pk)
        if getattr(obj, m.status_field) and not m.can_toggle(obj):
            messages.error(request, f"This {m.title.lower()} cannot be deactivated right now.")
        else:
            new = not getattr(obj, m.status_field)
            setattr(obj, m.status_field, new)
            obj.save(update_fields=[m.status_field])
            audit.log(m.key, "activated" if new else "deactivated", request=request, record_ref=m.label(obj))
            messages.success(request, f"{m.title} '{m.label(obj)}' {'activated' if new else 'deactivated'}.")
        return redirect(request.POST.get("next") or url("list"))

    return list_view, create_view, detail_view, edit_view, toggle_view


def make_urls(masters):
    urls = []
    for m in masters:
        lv, cv, dv, ev, tv = make_views(m)
        s = m.slug
        urls += [path(f"{s}/", lv, name=f"{m.key}_list"), path(f"{s}/new/", cv, name=f"{m.key}_create"),
                 path(f"{s}/<int:pk>/", dv, name=f"{m.key}_detail"), path(f"{s}/<int:pk>/edit/", ev, name=f"{m.key}_edit"),
                 path(f"{s}/<int:pk>/toggle/", tv, name=f"{m.key}_toggle")]
    return urls
