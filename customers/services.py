from django.db import transaction

from core.numbering import next_number

from .models import Customer


def _norm_email(e):
    e = (e or "").strip().lower()
    return e or None


def duplicate_errors(mobile, email, exclude_pk=None):
    """Business rule: mobile is unique per customer; email is unique when provided."""
    errs = {}
    qs = Customer.objects.all()
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if mobile and qs.filter(mobile=mobile).exists():
        errs["mobile"] = "A customer with this mobile number already exists."
    if email and qs.filter(email__iexact=email).exists():
        errs["email"] = "A customer with this email already exists."
    return errs


@transaction.atomic
def create_customer(*, name, mobile, address, city, state, pincode, email=None, alternate_contact="", remarks="", user=None):
    return Customer.objects.create(customer_id=next_number("customer"), user=user, name=name, mobile=mobile, email=_norm_email(email),
                                   alternate_contact=alternate_contact, address=address, city=city, state=state, pincode=pincode, remarks=remarks)


@transaction.atomic
def attach_registered_user(user, *, name, mobile, address, city, state, pincode):
    """Self-registration: link to an existing walk-in customer with the same mobile, else create a new customer."""
    existing = Customer.objects.filter(mobile=mobile, user__isnull=True).first()
    if existing:
        existing.user, existing.name, existing.address, existing.city, existing.state, existing.pincode = user, name, address, city, state, pincode
        existing.email = user.email
        existing.save()
        return existing
    return create_customer(name=name, mobile=mobile, email=user.email, address=address, city=city, state=state, pincode=pincode, user=user)


def customer_for_user(user):
    """Customer record for a customer-role login (created from the profile if somehow missing)."""
    c = Customer.objects.filter(user=user).first()
    if c or user.role_code != "customer":
        return c
    p = user.profile
    return create_customer(name=p.full_name, mobile=user.mobile or "", email=user.email, address=p.address or "-", city=p.city or "-",
                           state=p.state or "-", pincode=p.pincode or "000000", user=user)


def sync_from_user(user):
    """Profile edit by the customer -> Customer record."""
    c = Customer.objects.filter(user=user).first()
    if not c:
        return
    p = user.profile
    c.name, c.email, c.mobile = p.full_name, user.email, user.mobile or c.mobile
    if p.address: c.address = p.address
    if p.city: c.city = p.city
    if p.state: c.state = p.state
    if p.pincode: c.pincode = p.pincode
    c.save()


def sync_to_user(customer):
    """Owner edit of a customer -> linked login/profile."""
    u = customer.user
    if not u:
        return
    u.email, u.mobile = customer.email or u.email, customer.mobile
    u.is_active = customer.is_active
    u.save()
    p = u.profile
    p.full_name, p.address, p.city, p.state, p.pincode = customer.name, customer.address, customer.city, customer.state, customer.pincode
    p.save()
