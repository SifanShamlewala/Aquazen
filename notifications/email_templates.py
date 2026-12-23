"""Default email templates + rendering. Placeholders use {name}; unknown placeholders are left untouched (never raises)."""
DEFAULTS = {
    "registration": ("Registration", "Welcome to {business}", "Hello {name},\n\n{message}\n\n{business}\n{contact}", "name, message, business, contact"),
    "otp": ("OTP verification", "Your {business} password reset OTP", "Hello {name},\n\nYour {business} password reset OTP is: {otp}\n\nIt is valid for {minutes} minutes. Do not share this code with anyone.\nIf you did not request this, you can ignore this email.", "name, otp, minutes, business"),
    "job": ("Job assignments (technician)", "{title}", "Hello {name},\n\n{message}\n\nPlease check your {business} technician dashboard for details.", "name, title, message, business"),
    "service": ("Service updates (customer)", "{title}", "Hello {name},\n\n{message}\n\nYou can track everything from your {business} customer portal.\n{contact}", "name, title, message, business, contact"),
    "invoice": ("Invoices", "{title}", "Hello {name},\n\n{message}\n\nYou can view, download and pay your invoice from your customer portal.\n\n{business}\n{contact}", "name, title, message, business, contact"),
    "payment": ("Payments", "{title}", "Hello {name},\n\n{message}\n\nThank you,\n{business}\n{contact}", "name, title, message, business, contact"),
    "reminder": ("Maintenance & warranty reminders", "{title}", "Hello {name},\n\n{message}\n\nBook a service from your customer portal or call us on {contact}.\n\n{business}", "name, title, message, business, contact"),
    "general": ("General notifications", "{title}", "Hello {name},\n\n{message}\n\n{business}", "name, title, message, business"),
}
TYPE_TO_KEY = {"registration": "registration", "job": "job", "service": "service", "sale": "service", "invoice": "invoice", "payment": "payment", "maintenance": "reminder", "warranty": "reminder"}
SAMPLE = {"name": "Anita", "title": "Upcoming filter replacement", "message": "Sediment Filter on AQU-UNIT-0001 is due in 7 days (27-12-2026).", "otp": "482913", "minutes": 10}


class _Safe(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def get_template(key):
    from .models import EmailTemplate
    row = EmailTemplate.objects.filter(key=key).first()
    if row:
        return row.subject, row.body
    d = DEFAULTS[key]
    return d[1], d[2]


def render_email(key, **ctx):
    from core.models import BusinessProfile
    biz = BusinessProfile.get()
    ctx.setdefault("business", biz.business_name)
    ctx.setdefault("contact", biz.contact_number or biz.business_email or "")
    subject, body = get_template(key if key in DEFAULTS else "general")
    return subject.format_map(_Safe(ctx)).strip(), body.format_map(_Safe(ctx)).strip()
