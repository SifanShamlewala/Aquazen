import mimetypes
from datetime import time as dtime
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from billing.pdf import render_pdf
from core import validators as v
from core.decorators import owner_required, technician_required
from core.listing import build_listing
from core.models import BusinessProfile
from core.parsing import parse_date_field, parse_decimal
from customers.models import Customer
from inventory import services as inventory
from machines.models import ROUnit
from masters.models import Product, ServiceMaster

from . import services as svc
from .models import (JOB_TYPES, PRIORITIES, PROBLEM_CATEGORIES, REQUEST_TYPES, ServiceCompletionReport, ServiceImage, ServiceJob, ServiceRequest)
from .services import ERRORS


def _time(raw, errs):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        h, m = raw.split(":")[:2]
        return dtime(int(h), int(m))
    except (ValueError, TypeError):
        errs.append("Scheduled time: enter a valid time.")
        return None


def can_view_job(user, job):
    if not user.is_authenticated or not user.is_active:
        return False
    if user.role_code == "owner":
        return True
    if user.role_code == "technician":
        return job.technician_id == user.pk
    return user.role_code == "customer" and job.customer.user_id == user.pk


def _upload_images(request, field="images", limit=3):
    files = request.FILES.getlist(field)[:limit]
    biz = BusinessProfile.get()
    errs = [f"{f.name}: {e}" for f in files if (e := v.upload_error(f, biz.upload_max_mb))]
    return files, errs


# ================================================================== owner: service requests
@owner_required
def request_list(request):
    listing = build_listing(
        request, ServiceRequest.objects.select_related("customer", "ro_unit"), per_page=12, date_field="request_date", date_is_datetime=True,
        search_fields=("request_number", "customer__name", "customer__customer_id", "ro_unit__unit_id", "ro_unit__serial_number", "problem_description"),
        sort_map={"number": "request_number", "date": "request_date", "customer": "customer__name", "status": "status", "priority": "priority", "type": "request_type"},
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": ServiceRequest.STATUS}, {"name": "type", "label": "Type", "field": "request_type", "choices": REQUEST_TYPES},
                 {"name": "priority", "label": "Priority", "field": "priority", "choices": PRIORITIES}])
    return render(request, "service/request_list.html", {"listing": listing})


def _units_json_ctx():
    return {"customers": Customer.objects.filter(status="active").order_by("name"),
            "units": ROUnit.objects.exclude(status="deactivated").filter(verification_status="verified").select_related("ro_model__brand", "customer").order_by("unit_id")}


@owner_required
def request_create(request):
    errors, form = [], {"priority": "normal", "request_type": "repair"}
    if request.method == "POST":
        p = form = request.POST
        customer = Customer.objects.filter(pk=p.get("customer")).first() if (p.get("customer") or "").isdigit() else None
        unit = ROUnit.objects.filter(pk=p.get("ro_unit")).first() if (p.get("ro_unit") or "").isdigit() else None
        pref = parse_date_field(p.get("preferred_date"), "Preferred visit date", errors, allow_future=True, required=False)
        files, ferrs = _upload_images(request)
        errors += ferrs
        if not customer or not unit:
            errors.append("Select the customer and the machine.")
        if not errors:
            try:
                req = svc.create_request(customer=customer, ro_unit=unit, request_type=p.get("request_type", ""), problem_category=p.get("problem_category", "other"), description=p.get("problem_description", ""),
                                         priority=p.get("priority", "normal"), preferred_date=pref, address=v.clean_str(p.get("service_address")), source="admin", user=request.user)
                for f in files:
                    svc.add_image(file=f, kind="problem", user=request.user, service_request=req)
                svc.notify_request_created(req)
                messages.success(request, f"Service request {req.request_number} created.")
                return redirect("service:request_detail", pk=req.pk)
            except ERRORS as e:
                errors.append(str(e))
    return render(request, "service/request_form.html", {"form": form, "errors": errors, "types": REQUEST_TYPES, "categories": PROBLEM_CATEGORIES, "priorities": PRIORITIES, "today": timezone.localdate().isoformat(), **_units_json_ctx()})


@owner_required
def request_detail(request, pk):
    r = get_object_or_404(ServiceRequest.objects.select_related("customer", "ro_unit__ro_model__brand", "coverage_decided_by"), pk=pk)
    ctx = {"r": r, "ws": svc.warranty_summary(r.ro_unit), "jobs": r.jobs.select_related("technician__profile"), "history": r.history.select_related("changed_by"), "images": r.images.all(),
           "open": r.status not in ("completed", "cancelled", "rejected"), "needs_coverage": r.request_type in svc.COVERAGE_DECISION_TYPES}
    return render(request, "service/request_detail.html", ctx)


@owner_required
@require_POST
def request_action(request, pk):
    action, note = request.POST.get("action", ""), v.clean_str(request.POST.get("note"))
    target = {"review": "under_review", "approve": "approved", "reject": "rejected", "cancel": "cancelled", "waiting_customer": "waiting_customer"}.get(action)
    try:
        if not target:
            raise svc.ServiceError("Unknown action.")
        r = svc.set_request_status(pk, target, user=request.user, note=note)
        svc.notify_request_status(r, target, note)
        messages.success(request, f"Request {r.request_number} is now '{r.get_status_display()}'.")
    except ERRORS as e:
        messages.error(request, str(e))
    return redirect("service:request_detail", pk=pk)


@owner_required
@require_POST
def request_coverage(request, pk):
    try:
        svc.decide_coverage(pk, request.POST.get("coverage", ""), user=request.user, note=v.clean_str(request.POST.get("note")))
        messages.success(request, "Coverage decision recorded.")
    except ERRORS as e:
        messages.error(request, str(e))
    return redirect("service:request_detail", pk=pk)


# ================================================================== owner: jobs
@owner_required
def job_list(request):
    listing = build_listing(
        request, ServiceJob.objects.select_related("customer", "technician__profile", "ro_unit"), per_page=12, date_field="scheduled_date",
        search_fields=("job_number", "customer__name", "ro_unit__unit_id", "technician__profile__full_name", "service_request__request_number"),
        sort_map={"number": "job_number", "date": "scheduled_date", "customer": "customer__name", "tech": "technician__profile__full_name", "status": "status", "priority": "priority"},
        filters=[{"name": "status", "label": "Status", "field": "status", "choices": ServiceJob.STATUS}, {"name": "type", "label": "Type", "field": "job_type", "choices": JOB_TYPES},
                 {"name": "tech", "label": "Technician", "field": "technician_id", "choices": [(t.pk, t.profile.full_name) for t in User.objects.filter(role__code="technician").select_related("profile").order_by("profile__full_name")]},
                 {"name": "priority", "label": "Priority", "field": "priority", "choices": PRIORITIES}])
    return render(request, "service/job_list.html", {"listing": listing})


def _tech_choices():
    techs = User.objects.filter(role__code="technician", is_active=True).select_related("profile").annotate(open_jobs=Count("service_jobs", filter=Q(service_jobs__status__in=ServiceJob.ACTIVE))).order_by("profile__full_name")
    return techs


@owner_required
def job_create(request):
    errors, form, req = [], {"priority": "normal", "scheduled_date": timezone.localdate().isoformat()}, None
    rid = request.POST.get("service_request") or request.GET.get("request")
    if rid and str(rid).isdigit():
        req = ServiceRequest.objects.select_related("customer", "ro_unit").filter(pk=rid).first()
    if not req and request.method == "GET" and (request.GET.get("unit") or "").isdigit():
        u = ROUnit.objects.filter(pk=request.GET["unit"]).first()
        if u:
            form.update({"customer": u.customer_id, "ro_unit": u.pk, "job_type": request.GET.get("type") if request.GET.get("type") in dict(JOB_TYPES) else "filter_replacement", "service_address": u.installation_address})
    if req and request.method == "GET":
        form.update({"customer": req.customer_id, "ro_unit": req.ro_unit_id, "job_type": svc.REQ_TO_JOB_TYPE.get(req.request_type, "repair"), "priority": req.priority,
                     "service_address": req.service_address, "description": req.problem_description,
                     "scheduled_date": max(req.preferred_date, timezone.localdate()).isoformat() if req.preferred_date else form["scheduled_date"]})
    if request.method == "POST":
        p = form = request.POST
        customer = req.customer if req else (Customer.objects.filter(pk=p.get("customer")).first() if (p.get("customer") or "").isdigit() else None)
        unit = req.ro_unit if req else (ROUnit.objects.filter(pk=p.get("ro_unit")).first() if (p.get("ro_unit") or "").isdigit() else None)
        tech = User.objects.filter(pk=p.get("technician"), role__code="technician").first() if (p.get("technician") or "").isdigit() else None
        sdate = parse_date_field(p.get("scheduled_date"), "Scheduled date", errors, allow_future=True)
        stime = _time(p.get("scheduled_time"), errors)
        if not customer or not unit:
            errors.append("Select the customer and the machine.")
        if not tech:
            errors.append("Select a technician.")
        if not errors:
            try:
                job = svc.create_job(job_type=p.get("job_type", ""), customer=customer, ro_unit=unit, technician=tech, scheduled_date=sdate, scheduled_time=stime, address=v.clean_str(p.get("service_address")),
                                     priority=p.get("priority", "normal"), description=v.clean_str(p.get("description")), service_request=req, user=request.user)
                svc.notify_job_assigned(job)
                if req:
                    svc.notify_request_status(req, "approved")
                messages.success(request, f"Job {job.job_number} created and assigned to {tech.display_name}.")
                return redirect("service:job_detail", pk=job.pk)
            except ERRORS as e:
                errors.append(str(e))
    return render(request, "service/job_form.html", {"form": form, "errors": errors, "req": req, "job_types": JOB_TYPES, "priorities": PRIORITIES, "techs": _tech_choices(), "today": timezone.localdate().isoformat(), **_units_json_ctx()})


@owner_required
def job_detail(request, pk):
    j = get_object_or_404(ServiceJob.objects.select_related("customer", "ro_unit__ro_model__brand", "technician__profile", "service_request", "created_by"), pk=pk)
    ctx = {"j": j, "history": j.history.select_related("changed_by"), "assignments": j.assignments.select_related("technician__profile", "assigned_by"), "services": j.service_items.select_related("service"),
           "parts": j.spare_parts.select_related("product__unit"), "images": j.images.all(), "ws": svc.warranty_summary(j.ro_unit), "techs": _tech_choices().exclude(pk=j.technician_id),
           "priorities": PRIORITIES, "report": getattr(j, "report", None) if hasattr(j, "report") else None, "problems": svc.completion_problems(j) if j.status == "submitted_for_review" else [], "bill": j.invoices.exclude(status="cancelled").first()}
    return render(request, "service/job_detail.html", ctx)


@owner_required
@require_POST
def job_edit(request, pk):
    p, errs = request.POST, []
    sdate = parse_date_field(p.get("scheduled_date"), "Scheduled date", errs, allow_future=True)
    stime = _time(p.get("scheduled_time"), errs)
    if p.get("priority") not in dict(PRIORITIES):
        errs.append("Choose a valid priority.")
    try:
        if errs:
            raise svc.ServiceError(errs[0])
        job, changes = svc.update_job(pk, scheduled_date=sdate, scheduled_time=stime, priority=p["priority"], description=v.clean_str(p.get("description")), user=request.user)
        svc.notify_job_changes(job, changes)
        messages.success(request, "Job updated." if any(changes.values()) else "No changes.")
    except ERRORS as e:
        messages.error(request, str(e))
    return redirect("service:job_detail", pk=pk)


@owner_required
@require_POST
def job_assign(request, pk):
    tech = User.objects.filter(pk=request.POST.get("technician"), role__code="technician").first() if (request.POST.get("technician") or "").isdigit() else None
    try:
        job, old = svc.reassign_job(pk, tech, user=request.user, reason=v.clean_str(request.POST.get("reason")))
        svc.notify_job_assigned(job, reassigned_from=old)
        messages.success(request, f"Job reassigned to {tech.display_name}.")
    except ERRORS as e:
        messages.error(request, str(e))
    return redirect("service:job_detail", pk=pk)


@owner_required
@require_POST
def job_cancel(request, pk):
    reason = v.clean_str(request.POST.get("reason"))
    try:
        job = svc.cancel_job(pk, user=request.user, reason=reason)
        svc.notify_job_cancelled(job, reason)
        messages.success(request, f"Job {job.job_number} cancelled.")
    except ERRORS as e:
        messages.error(request, str(e))
    return redirect("service:job_detail", pk=pk)


@owner_required
@require_POST
def job_review(request, pk):
    decision, note = request.POST.get("decision"), v.clean_str(request.POST.get("note"))
    try:
        if decision == "approve":
            job, report = svc.complete_job(pk, user=request.user)
            svc.notify_completed(job)
            messages.success(request, f"Job approved. Stock issued and completion report {report.report_number} generated.")
        elif decision == "reject":
            job = svc.reject_for_rework(pk, user=request.user, note=note)
            svc.notify_rework(job, note)
            messages.success(request, "Job returned to the technician for rework.")
        else:
            raise svc.ServiceError("Choose approve or reject.")
    except ERRORS as e:
        messages.error(request, str(e))
    return redirect("service:job_detail", pk=pk)


@owner_required
def assignment(request):
    pending = ServiceRequest.objects.filter(status__in=["approved", "waiting_customer"]).exclude(jobs__status__in=ServiceJob.ACTIVE).select_related("customer", "ro_unit").order_by("-priority", "request_date").distinct()
    today = timezone.localdate()
    techs = []
    for t in User.objects.filter(role__code="technician", is_active=True).select_related("profile").order_by("profile__full_name"):
        jobs = t.service_jobs.filter(status__in=ServiceJob.ACTIVE).select_related("customer", "ro_unit").order_by("scheduled_date")
        techs.append({"t": t, "jobs": jobs, "today": jobs.filter(scheduled_date=today).count(), "total": jobs.count()})
    return render(request, "service/assignment.html", {"pending": pending, "techs": techs, "today": today})


# ================================================================== shared: photos + reports
def _photo_access(user, img):
    if not user.is_authenticated or not user.is_active:
        return False
    if user.role_code == "owner":
        return True
    if img.job_id:
        return can_view_job(user, img.job) and (user.role_code != "customer" or False)
    r = img.service_request
    if user.role_code == "customer":
        return r.customer.user_id == user.pk
    if user.role_code == "technician":
        return r.jobs.filter(technician=user).exists()
    return False


def photo(request, pk):
    img = get_object_or_404(ServiceImage.objects.select_related("job__customer", "service_request__customer"), pk=pk)
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if not _photo_access(request.user, img):
        raise Http404
    ctype = mimetypes.guess_type(img.file.name)[0] or "application/octet-stream"
    resp = FileResponse(img.file.open("rb"), content_type=ctype)
    resp["Cache-Control"] = "private, max-age=300"
    return resp


def _report_for(request, pk):
    rep = get_object_or_404(ServiceCompletionReport.objects.select_related("job__customer", "job__technician"), pk=pk)
    if not can_view_job(request.user, rep.job):
        raise Http404
    return rep


def report_detail(request, pk):
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    rep = _report_for(request, pk)
    return render(request, "service/report_detail.html", {"rep": rep, "d": rep.data, "images": rep.job.images.all() if request.user.role_code != "customer" else []})


def report_pdf(request, pk):
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    rep = _report_for(request, pk)
    data = render_pdf("service/report_pdf.html", {"rep": rep, "d": rep.data, "biz": BusinessProfile.get()})
    resp = HttpResponse(data, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{rep.report_number}.pdf"'
    return resp


# ================================================================== technician portal
def _tech_job(request, pk):
    job = ServiceJob.objects.select_related("customer", "ro_unit__ro_model__brand", "service_request").filter(pk=pk, technician=request.user).first()
    if not job:
        raise Http404   # other technicians' jobs are invisible
    return job


@technician_required
def my_jobs(request):
    qs = ServiceJob.objects.filter(technician=request.user).select_related("customer", "ro_unit")
    if not request.GET.get("status"):
        qs = qs.filter(status__in=ServiceJob.ACTIVE)
    listing = build_listing(request, qs, per_page=12, date_field="scheduled_date", default_sort="scheduled_date",
                            search_fields=("job_number", "customer__name", "ro_unit__unit_id", "service_address"),
                            sort_map={"number": "job_number", "date": "scheduled_date", "customer": "customer__name", "status": "status", "priority": "priority"},
                            filters=[{"name": "status", "label": "Status", "field": "status", "choices": ServiceJob.STATUS}, {"name": "type", "label": "Type", "field": "job_type", "choices": JOB_TYPES}])
    return render(request, "service/my_jobs.html", {"listing": listing, "title": "My Assigned Jobs", "history": False})


@technician_required
def my_job_history(request):
    qs = ServiceJob.objects.filter(technician=request.user, status__in=["completed", "cancelled"]).select_related("customer", "ro_unit")
    listing = build_listing(request, qs, per_page=12, date_field="scheduled_date", default_sort="-scheduled_date", search_fields=("job_number", "customer__name", "ro_unit__unit_id"),
                            sort_map={"number": "job_number", "date": "scheduled_date", "customer": "customer__name", "status": "status"},
                            filters=[{"name": "status", "label": "Status", "field": "status", "choices": [("completed", "Completed"), ("cancelled", "Cancelled")]}, {"name": "type", "label": "Type", "field": "job_type", "choices": JOB_TYPES}])
    return render(request, "service/my_jobs.html", {"listing": listing, "title": "Job History", "history": True})


@technician_required
def my_reports(request):
    qs = ServiceCompletionReport.objects.filter(job__technician=request.user).select_related("job__customer", "job__ro_unit")
    listing = build_listing(request, qs, per_page=12, search_fields=("report_number", "job__job_number", "job__customer__name"), default_sort="-id", date_field="generated_at", date_is_datetime=True,
                            sort_map={"number": "report_number", "date": "generated_at"})
    return render(request, "service/my_reports.html", {"listing": listing})


@technician_required
def my_job_detail(request, pk):
    j = _tech_job(request, pk)
    parts_products = [(p, inventory.available_stock(p)) for p in Product.objects.filter(is_active=True).exclude(product_type="complete_unit").select_related("unit").order_by("name")]
    ctx = {"j": j, "ws": svc.warranty_summary(j.ro_unit), "history": j.history.select_related("changed_by")[:8], "services": ServiceMaster.objects.filter(is_active=True).order_by("name"),
           "chosen": set(j.service_items.values_list("service_id", flat=True)), "parts": j.spare_parts.select_related("product__unit"), "images": j.images.all(), "editable": j.status in svc.EDITABLE,
           "products": parts_products, "past": ServiceJob.objects.filter(ro_unit=j.ro_unit, status="completed").exclude(pk=j.pk).order_by("-completed_at")[:5],
           "problems": svc.completion_problems(j), "can_photo": j.status in svc.EDITABLE + ("accepted", "rejected_for_rework", "assigned"), "report": getattr(j, "report", None) if j.status == "completed" else None}
    return render(request, "service/my_job_detail.html", ctx)


def _back(pk):
    return redirect("service:my_job_detail", pk=pk)


@technician_required
@require_POST
def my_job_action(request, pk):
    _tech_job(request, pk)
    action = request.POST.get("action", "")
    try:
        job = svc.technician_action(pk, request.user, action, v.clean_str(request.POST.get("note")))
        svc.notify_tech_action(job, action)
        messages.success(request, f"Job is now '{job.get_status_display()}'.")
    except ERRORS as e:
        messages.error(request, str(e))
    return _back(pk)


@technician_required
@require_POST
def my_job_work(request, pk):
    _tech_job(request, pk)
    p = request.POST
    try:
        svc.save_work(pk, request.user, inspection_notes=p.get("inspection_notes", ""), diagnosis=p.get("diagnosis", ""), work_performed=p.get("work_performed", ""),
                      service_notes=p.get("service_notes", ""), completion_remarks=p.get("completion_remarks", ""), service_ids=[int(x) for x in p.getlist("services") if x.isdigit()])
        messages.success(request, "Work details saved.")
    except ERRORS as e:
        messages.error(request, str(e))
    return _back(pk)


@technician_required
@require_POST
def my_job_part_add(request, pk):
    _tech_job(request, pk)
    errs, p = [], request.POST
    prod = Product.objects.filter(pk=p.get("product")).first() if (p.get("product") or "").isdigit() else None
    qty = parse_decimal(p.get("quantity"), "Quantity", errs, positive=True, max_=10**5)
    try:
        if not prod:
            errs.append("Choose a part.")
        if errs:
            raise svc.ServiceError(errs[0])
        svc.add_spare_part(pk, request.user, prod, qty, v.clean_str(p.get("replaced_component")))
        messages.success(request, f"{prod.name} added.")
    except ERRORS as e:
        messages.error(request, str(e))
    return _back(pk)


@technician_required
@require_POST
def my_job_part_remove(request, pk, part_id):
    _tech_job(request, pk)
    try:
        svc.remove_spare_part(pk, request.user, part_id)
        messages.success(request, "Part removed.")
    except ERRORS as e:
        messages.error(request, str(e))
    return _back(pk)


@technician_required
@require_POST
def my_job_photo(request, pk):
    job = _tech_job(request, pk)
    files, errs = _upload_images(request, "photos", limit=6)
    kind = request.POST.get("kind", "")
    try:
        if not files:
            errs.append("Choose at least one photo.")
        if errs:
            raise svc.ServiceError(errs[0])
        for f in files:
            svc.add_image(file=f, kind=kind, user=request.user, job=job, caption=v.clean_str(request.POST.get("caption")))
        messages.success(request, f"{len(files)} photo(s) uploaded.")
    except ERRORS as e:
        messages.error(request, str(e))
    return _back(pk)


@technician_required
@require_POST
def my_job_confirm(request, pk):
    _tech_job(request, pk)
    p = request.POST
    try:
        svc.record_confirmation(pk, request.user, mode=p.get("mode", ""), name=p.get("name", ""), note=p.get("note", ""))
        messages.success(request, "Customer confirmation recorded.")
    except ERRORS as e:
        messages.error(request, str(e))
    return _back(pk)


@technician_required
@require_POST
def my_job_submit(request, pk):
    _tech_job(request, pk)
    try:
        job = svc.submit_for_review(pk, request.user)
        svc.notify_submitted(job)
        messages.success(request, "Submitted for owner review. Spare parts are reserved until approval.")
    except ERRORS as e:
        messages.error(request, str(e))
    return _back(pk)
