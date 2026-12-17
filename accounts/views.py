from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from audit import services as audit
from core import validators as v
from core.decorators import owner_required
from core.listing import build_listing
from notifications.services import notify
from customers import services as cust_services
from customers.models import Customer

from .backends import find_user
from .models import Role, User
from .services import create_user, issue_otp, send_registration_notifications, verify_otp

HOME = {"owner": "core:admin_dashboard", "technician": "core:technician_dashboard", "customer": "core:customer_dashboard"}


def role_home(user):
    return HOME.get(user.role_code, "accounts:login")


# ------------------------------------------------------------------ login / logout
def login_view(request):
    if request.user.is_authenticated:
        return redirect(role_home(request.user))
    error, ident = "", ""
    if request.method == "POST":
        ident, pw = v.clean_str(request.POST.get("identifier")), request.POST.get("password", "")
        ip = audit.client_ip(request) or "unknown"
        ip_key = f"loginfail:{ip}"
        user = find_user(ident)
        if cache.get(ip_key, 0) >= settings.IP_FAIL_LIMIT:
            error = "Too many failed attempts from your network. Please try again later."
        elif user and user.is_locked:
            error = "This account is temporarily locked after repeated failed attempts. Try again later."
        else:
            auth_user = authenticate(request, username=ident, password=pw)
            if auth_user:
                auth_user.clear_failed_logins()
                cache.delete(ip_key)
                login(request, auth_user)
                audit.log("accounts", "login", request=request, user=auth_user, record_ref=auth_user.username)
                nxt = request.POST.get("next") or request.GET.get("next")
                if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}) and not nxt.startswith("/accounts/login"):
                    return redirect(nxt)
                return redirect(role_home(auth_user))
            if user and not user.is_active and user.check_password(pw):
                error = "Your account has been deactivated. Please contact the business owner."
            else:
                error = "Invalid credentials."
            cache.set(ip_key, cache.get(ip_key, 0) + 1, 900)
            if user:
                user.register_failed_login()
            audit.log("accounts", "login_failed", request=request, record_ref=ident[:100], remarks="Failed login attempt")
    return render(request, "auth/login.html", {"error": error, "identifier": ident, "next": request.GET.get("next", "")})


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        audit.log("accounts", "logout", request=request, record_ref=request.user.username)
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("accounts:login")


# ------------------------------------------------------------------ registration
def register(request):
    if request.user.is_authenticated:
        return redirect(role_home(request.user))
    errors = {}
    if request.method == "POST":
        p = request.POST
        f = {k: v.clean_str(p.get(k)) for k in ("full_name", "email", "mobile", "address", "city", "state", "pincode")}
        f["email"] = f["email"].lower()
        errors["full_name"] = v.required_error(f["full_name"], "Full name")
        errors["email"] = v.email_error(f["email"])
        errors["mobile"] = v.mobile_error(f["mobile"])
        errors["address"] = v.required_error(f["address"], "Address")
        errors["city"] = v.required_error(f["city"], "City")
        errors["state"] = v.required_error(f["state"], "State")
        errors["pincode"] = v.pincode_error(f["pincode"])
        pw_errs = v.password_errors(p.get("password"), p.get("confirm_password"))
        if not p.get("password"):
            pw_errs = ["Password is required."]
        errors["password"] = " ".join(pw_errs)
        if not errors["email"] and User.objects.filter(email__iexact=f["email"]).exists():
            errors["email"] = "This email is already registered."
        if not errors["mobile"] and User.objects.filter(mobile=f["mobile"]).exists():
            errors["mobile"] = "This mobile number is already registered."
        existing = Customer.objects.filter(mobile=f["mobile"]).first() if not errors.get("mobile") else None
        if existing and existing.user_id:
            errors["mobile"] = "This mobile number is already registered."
        if not errors.get("email") and Customer.objects.filter(email__iexact=f["email"]).exclude(pk=existing.pk if existing else 0).exists():
            errors["email"] = "This email is already registered."
        errors = {k: e for k, e in errors.items() if e}
        if not errors:
            try:
                with transaction.atomic():
                    user = create_user(username=f["email"], email=f["email"], password=p["password"], role_code=Role.CUSTOMER,
                                       full_name=f["full_name"], mobile=f["mobile"], address=f["address"], city=f["city"],
                                       state=f["state"], pincode=f["pincode"])
                    cust = cust_services.attach_registered_user(user, name=f["full_name"], mobile=f["mobile"], address=f["address"], city=f["city"],
                                                                state=f["state"], pincode=f["pincode"])
                    audit.log("accounts", "customer_registered", request=request, user=user, record_ref=cust.customer_id)
            except Exception:  # race on unique constraints
                errors["email"] = "Could not register with these details (email or mobile already in use)."
            else:
                send_registration_notifications(user)
                messages.success(request, "Registration successful. Please sign in.")
                return redirect("accounts:login")
    return render(request, "auth/register.html", {"form": request.POST, "errors": errors})


# ------------------------------------------------------------------ forgot password (email OTP)
def forgot_password(request):
    errors = {}
    if request.method == "POST":
        email = v.clean_str(request.POST.get("email")).lower()
        err = v.email_error(email)
        if err:
            errors["email"] = err
        else:
            user = User.objects.filter(email__iexact=email, is_active=True).first()
            if user:
                ok, reason = issue_otp(user)
                if not ok:
                    messages.warning(request, "An OTP was sent recently or the hourly limit was reached. Please wait before requesting another.")
                audit.log("accounts", "password_reset_requested", request=request, user=user, record_ref=user.username)
            request.session["reset_email"] = email
            request.session.pop("reset_user_id", None)
            messages.info(request, "If this email is registered, a 6-digit OTP has been sent to it.")
            return redirect("accounts:verify_otp")
    return render(request, "auth/forgot_password.html", {"form": request.POST, "errors": errors})


def verify_otp_view(request):
    email = request.session.get("reset_email")
    if not email:
        return redirect("accounts:forgot_password")
    error = ""
    if request.method == "POST":
        otp = v.clean_str(request.POST.get("otp"))
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if not otp.isdigit() or len(otp) != 6:
            error = "Enter the 6-digit OTP."
        elif not user:
            error = "Incorrect OTP."
        else:
            ok, msg = verify_otp(user, otp)
            if ok:
                request.session["reset_user_id"] = user.pk
                request.session["reset_until"] = (timezone.now() + __import__("datetime").timedelta(minutes=10)).timestamp()
                return redirect("accounts:reset_password")
            error = msg
            audit.log("accounts", "otp_failed", request=request, user=user, record_ref=user.username, remarks=msg)
    return render(request, "auth/verify_otp.html", {"error": error, "email": email})


@require_POST
def resend_otp(request):
    email = request.session.get("reset_email")
    if not email:
        return redirect("accounts:forgot_password")
    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if user:
        ok, reason = issue_otp(user)
        if ok:
            messages.success(request, "A new OTP has been sent.")
        elif reason == "cooldown":
            messages.warning(request, f"Please wait {settings.OTP_RESEND_COOLDOWN_SECONDS} seconds before requesting another OTP.")
        else:
            messages.error(request, "OTP request limit reached. Try again in an hour.")
    else:
        messages.info(request, "If this email is registered, a new OTP has been sent.")
    return redirect("accounts:verify_otp")


def reset_password(request):
    uid, until = request.session.get("reset_user_id"), request.session.get("reset_until", 0)
    if not uid or until < timezone.now().timestamp():
        messages.error(request, "Your reset session is not valid or has expired. Please start again.")
        return redirect("accounts:forgot_password")
    user = get_object_or_404(User, pk=uid, is_active=True)
    errors = {}
    if request.method == "POST":
        errs = v.password_errors(request.POST.get("password"), request.POST.get("confirm_password"))
        if errs:
            errors["password"] = " ".join(errs)
        else:
            user.set_password(request.POST["password"])
            user.failed_login_count, user.locked_until = 0, None
            user.save()
            for k in ("reset_email", "reset_user_id", "reset_until"):
                request.session.pop(k, None)
            audit.log("accounts", "password_reset", request=request, user=user, record_ref=user.username)
            notify(user, "Password changed", "Your Aquazen password was reset successfully. If this wasn't you, contact the business immediately.",
                   notif_type="security", module="accounts", record_id=user.pk)
            messages.success(request, "Password reset successful. Please sign in with your new password.")
            return redirect("accounts:login")
    return render(request, "auth/reset_password.html", {"errors": errors})


# ------------------------------------------------------------------ profile
@login_required
def profile(request):
    user, prof = request.user, request.user.profile
    errors = {}
    if request.method == "POST":
        p = request.POST
        f = {k: v.clean_str(p.get(k)) for k in ("full_name", "email", "mobile", "address", "city", "state", "pincode")}
        f["email"] = f["email"].lower()
        errors["full_name"] = v.required_error(f["full_name"], "Full name")
        errors["email"] = v.email_error(f["email"])
        errors["mobile"] = v.mobile_error(f["mobile"], required=user.role_code == "customer")
        errors["pincode"] = v.pincode_error(f["pincode"], required=False)
        changed_contact = f["email"] != user.email or (f["mobile"] or None) != user.mobile
        if changed_contact and not user.check_password(p.get("current_password", "")):
            errors["current_password"] = "Enter your current password to change email or mobile."
        if not errors.get("email") and User.objects.filter(email__iexact=f["email"]).exclude(pk=user.pk).exists():
            errors["email"] = "This email is already in use."
        if f["mobile"] and not errors.get("mobile") and User.objects.filter(mobile=f["mobile"]).exclude(pk=user.pk).exists():
            errors["mobile"] = "This mobile number is already in use."
        if user.role_code == "customer":
            others = Customer.objects.exclude(user=user)
            if not errors.get("email") and others.filter(email__iexact=f["email"]).exists():
                errors["email"] = "This email is already in use."
            if f["mobile"] and not errors.get("mobile") and others.filter(mobile=f["mobile"]).exists():
                errors["mobile"] = "This mobile number is already in use."
        errors = {k: e for k, e in errors.items() if e}
        if not errors:
            before = {"full_name": prof.full_name, "email": user.email, "mobile": user.mobile, "city": prof.city}
            with transaction.atomic():
                user.email, user.mobile = f["email"], f["mobile"] or None
                if user.role_code == "customer":
                    user.username = user.username if user.username != before["email"] else f["email"]
                user.save()
                for k in ("full_name", "address", "city", "state", "pincode"):
                    setattr(prof, k, f[k])
                prof.save()
                if user.role_code == "customer":
                    cust_services.customer_for_user(user)
                    cust_services.sync_from_user(user)
                audit.log("accounts", "profile_updated", request=request, record_ref=user.username, previous=before,
                          updated={"full_name": f["full_name"], "email": f["email"], "mobile": f["mobile"], "city": f["city"]})
            messages.success(request, "Profile updated.")
            return redirect("accounts:profile")
        form = p
    else:
        form = {"full_name": prof.full_name, "email": user.email, "mobile": user.mobile or "", "address": prof.address,
                "city": prof.city, "state": prof.state, "pincode": prof.pincode}
    return render(request, "accounts/profile.html", {"form": form, "errors": errors, "prof": prof})


@login_required
def change_password(request):
    errors = {}
    if request.method == "POST":
        p = request.POST
        if not request.user.check_password(p.get("current_password", "")):
            errors["current_password"] = "Current password is incorrect."
        errs = v.password_errors(p.get("new_password"), p.get("confirm_password"))
        if errs:
            errors["new_password"] = " ".join(errs)
        if not errors:
            request.user.set_password(p["new_password"])
            request.user.save()
            update_session_auth_hash(request, request.user)
            audit.log("accounts", "password_changed", request=request, record_ref=request.user.username)
            messages.success(request, "Password changed successfully.")
            return redirect("accounts:profile")
    return render(request, "accounts/change_password.html", {"errors": errors})


# ------------------------------------------------------------------ user management (owner)
@owner_required
def user_list(request):
    qs = User.objects.select_related("role", "profile")
    listing = build_listing(
        request, qs, search_fields=("username", "email", "mobile", "profile__full_name", "profile__employee_code"),
        sort_map={"name": "profile__full_name", "username": "username", "role": "role__code", "joined": "date_joined", "status": "is_active"},
        default_sort="-date_joined", date_field="date_joined", date_is_datetime=True,
        filters=[{"name": "role", "label": "Role", "field": "role__code", "choices": [(c, n) for c, n in Role.NAMES.items()]},
                 {"name": "status", "label": "Status", "field": "is_active", "cast": lambda x: x == "1", "choices": [("1", "Active"), ("0", "Inactive")]}])
    return render(request, "accounts/user_list.html", {"listing": listing})


def _uf_ctx(form, errors, mode, u=None):
    return {"form": form, "errors": errors, "mode": mode, "u": u,
            "role_options": [("technician", "Technician"), ("owner", "Business Owner")],
            "pw_label": "Password" if mode == "create" else "New password (leave blank to keep current)",
            "pw_required": mode == "create"}


def _collect_user_form(p):
    f = {k: v.clean_str(p.get(k)) for k in ("full_name", "username", "email", "mobile", "address", "city", "state", "pincode", "role")}
    f["email"] = f["email"].lower()
    return f


@owner_required
def user_create(request):
    errors = {}
    if request.method == "POST":
        p = request.POST
        f = _collect_user_form(p)
        errors["full_name"] = v.required_error(f["full_name"], "Full name")
        errors["username"] = v.required_error(f["username"], "Username")
        errors["email"] = v.email_error(f["email"])
        errors["mobile"] = v.mobile_error(f["mobile"])
        errors["pincode"] = v.pincode_error(f["pincode"], required=False)
        if f["role"] not in (Role.TECHNICIAN, Role.OWNER):
            errors["role"] = "Choose Technician or Owner. Customers are created from the Customers module."
        pw = v.password_errors(p.get("password"), p.get("confirm_password"))
        if pw:
            errors["password"] = " ".join(pw)
        if f["username"] and User.objects.filter(username__iexact=f["username"]).exists():
            errors["username"] = "Username already exists."
        if not errors.get("email") and User.objects.filter(email__iexact=f["email"]).exists():
            errors["email"] = "Email already in use."
        if not errors.get("mobile") and User.objects.filter(mobile=f["mobile"]).exists():
            errors["mobile"] = "Mobile number already in use."
        errors = {k: e for k, e in errors.items() if e}
        if not errors:
            with transaction.atomic():
                u = create_user(username=f["username"], email=f["email"], password=p["password"], role_code=f["role"], full_name=f["full_name"],
                                mobile=f["mobile"], address=f["address"], city=f["city"], state=f["state"], pincode=f["pincode"])
                audit.log("accounts", "user_created", request=request, record_ref=u.username, updated={"role": f["role"], "email": u.email})
            messages.success(request, f"User '{u.username}' created.")
            return redirect("accounts:user_detail", pk=u.pk)
        return render(request, "accounts/user_form.html", _uf_ctx(p, errors, "create"))
    return render(request, "accounts/user_form.html", _uf_ctx({"role": request.GET.get("role") if request.GET.get("role") in ("technician", "owner") else "technician"}, {}, "create"))


@owner_required
def user_detail(request, pk):
    from audit.models import AuditLog
    u = get_object_or_404(User.objects.select_related("role", "profile"), pk=pk)
    logs = AuditLog.objects.filter(user=u)[:10]
    return render(request, "accounts/user_detail.html", {"u": u, "logs": logs})


@owner_required
def user_edit(request, pk):
    u = get_object_or_404(User.objects.select_related("role", "profile"), pk=pk)
    prof, errors = u.profile, {}
    if request.method == "POST":
        p = request.POST
        f = _collect_user_form(p)
        errors["full_name"] = v.required_error(f["full_name"], "Full name")
        errors["email"] = v.email_error(f["email"])
        errors["mobile"] = v.mobile_error(f["mobile"], required=u.role_code != "owner")
        errors["pincode"] = v.pincode_error(f["pincode"], required=False)
        if not errors.get("email") and User.objects.filter(email__iexact=f["email"]).exclude(pk=u.pk).exists():
            errors["email"] = "Email already in use."
        if f["mobile"] and not errors.get("mobile") and User.objects.filter(mobile=f["mobile"]).exclude(pk=u.pk).exists():
            errors["mobile"] = "Mobile number already in use."
        new_pw = p.get("password", "")
        if new_pw:
            pw = v.password_errors(new_pw, p.get("confirm_password"))
            if pw:
                errors["password"] = " ".join(pw)
        errors = {k: e for k, e in errors.items() if e}
        if not errors:
            before = {"full_name": prof.full_name, "email": u.email, "mobile": u.mobile}
            with transaction.atomic():
                u.email, u.mobile = f["email"], f["mobile"] or None
                if new_pw:
                    u.set_password(new_pw)
                u.save()
                for k in ("full_name", "address", "city", "state", "pincode"):
                    setattr(prof, k, f[k])
                prof.save()
                audit.log("accounts", "user_updated", request=request, record_ref=u.username, previous=before,
                          updated={"full_name": f["full_name"], "email": u.email, "mobile": u.mobile}, remarks="Password reset by owner" if new_pw else "")
            messages.success(request, "User updated.")
            return redirect("accounts:user_detail", pk=u.pk)
        return render(request, "accounts/user_form.html", _uf_ctx(p, errors, "edit", u))
    form = {"full_name": prof.full_name, "username": u.username, "email": u.email, "mobile": u.mobile or "", "address": prof.address,
            "city": prof.city, "state": prof.state, "pincode": prof.pincode, "role": u.role_code}
    return render(request, "accounts/user_form.html", _uf_ctx(form, {}, "edit", u))


@owner_required
@require_POST
def user_toggle(request, pk):
    u = get_object_or_404(User, pk=pk)
    if u.pk == request.user.pk:
        messages.error(request, "You cannot deactivate your own account.")
    elif u.is_active and u.role_code == "owner" and User.objects.filter(role__code="owner", is_active=True).count() <= 1:
        messages.error(request, "At least one active owner is required.")
    else:
        u.is_active = not u.is_active
        u.save(update_fields=["is_active"])
        audit.log("accounts", "user_activated" if u.is_active else "user_deactivated", request=request, record_ref=u.username)
        messages.success(request, f"User '{u.username}' {'activated' if u.is_active else 'deactivated'}.")
    return redirect(request.POST.get("next") or "accounts:user_list")


@owner_required
def technician_list(request):
    qs = User.objects.filter(role__code="technician").select_related("profile")
    listing = build_listing(
        request, qs, search_fields=("username", "email", "mobile", "profile__full_name", "profile__employee_code", "profile__city"),
        sort_map={"code": "profile__employee_code", "name": "profile__full_name", "mobile": "mobile", "joined": "date_joined", "status": "is_active"},
        default_sort="profile__employee_code", date_field="date_joined", date_is_datetime=True,
        filters=[{"name": "status", "label": "Status", "field": "is_active", "cast": lambda x: x == "1", "choices": [("1", "Active"), ("0", "Inactive")]}])
    return render(request, "accounts/technician_list.html", {"listing": listing})
