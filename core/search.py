"""Owner-wide search across the main records (PDF §23)."""
from django.db.models import Q
from django.urls import reverse

LIMIT = 8


def _grp(title, qs, fmt):
    rows = [fmt(o) for o in qs[:LIMIT]]
    return (title, rows) if rows else None


def global_search(q):
    from accounts.models import User
    from billing.models import Invoice, Payment
    from customers.models import Customer
    from inventory.models import Purchase
    from machines.models import ROUnit, Warranty
    from maintenance.models import MaintenanceSchedule
    from masters.models import Product, Supplier
    from sales.models import Sale
    from service.models import ServiceJob, ServiceRequest
    q = (q or "").strip()
    if len(q) < 2:
        return []
    L = lambda url, *a: reverse(url, args=a)
    groups = [
        _grp("Customers", Customer.objects.filter(Q(name__icontains=q) | Q(customer_id__icontains=q) | Q(mobile__icontains=q) | Q(email__icontains=q) | Q(address__icontains=q)),
             lambda o: (f"{o.customer_id} · {o.name}", o.mobile, L("customers:customer_detail", o.pk))),
        _grp("RO units", ROUnit.objects.select_related("customer", "ro_model").filter(Q(unit_id__icontains=q) | Q(serial_number__icontains=q) | Q(customer__name__icontains=q)),
             lambda o: (f"{o.unit_id} · S/N {o.serial_number}", f"{o.customer.name} · {o.ro_model.name}", L("machines:unit_detail", o.pk))),
        _grp("Technicians", User.objects.filter(role__code="technician").filter(Q(profile__full_name__icontains=q) | Q(profile__employee_code__icontains=q) | Q(mobile__icontains=q)).select_related("profile"),
             lambda o: (f"{o.profile.employee_code} · {o.profile.full_name}", o.mobile or "", L("accounts:user_detail", o.pk))),
        _grp("Products & spare parts", Product.objects.filter(Q(name__icontains=q) | Q(code__icontains=q)), lambda o: (f"{o.code} · {o.name}", f"Stock {o.current_stock:g}", L("masters:product_detail", o.pk))),
        _grp("Suppliers", Supplier.objects.filter(Q(name__icontains=q) | Q(mobile__icontains=q) | Q(contact_person__icontains=q)), lambda o: (o.name, o.mobile, L("masters:supplier_detail", o.pk))),
        _grp("Purchases", Purchase.objects.select_related("supplier").filter(Q(purchase_number__icontains=q) | Q(supplier_invoice_number__icontains=q)), lambda o: (o.purchase_number, f"{o.supplier.name} · {o.get_status_display()}", L("inventory:purchase_detail", o.pk))),
        _grp("Sales", Sale.objects.select_related("customer").filter(Q(sale_number__icontains=q) | Q(customer__name__icontains=q)), lambda o: (o.sale_number, f"{o.customer.name} · {o.get_status_display()}", L("sales:sale_detail", o.pk))),
        _grp("Service requests", ServiceRequest.objects.select_related("customer").filter(Q(request_number__icontains=q) | Q(customer__name__icontains=q)), lambda o: (o.request_number, f"{o.customer.name} · {o.get_status_display()}", L("service:request_detail", o.pk))),
        _grp("Service jobs", ServiceJob.objects.select_related("customer").filter(Q(job_number__icontains=q)), lambda o: (o.job_number, f"{o.customer.name} · {o.get_status_display()}", L("service:job_detail", o.pk))),
        _grp("Maintenance", MaintenanceSchedule.objects.select_related("ro_unit").filter(Q(maintenance_number__icontains=q)), lambda o: (o.maintenance_number, f"{o.component_type.name} · due {o.due_date:%d-%m-%Y}", L("maintenance:schedule_detail", o.pk))),
        _grp("Warranties", Warranty.objects.select_related("customer").filter(Q(warranty_number__icontains=q) | Q(serial_number__icontains=q)), lambda o: (o.warranty_number, f"{o.customer.name} · {o.status_label}", L("maintenance:warranty_detail", o.pk))),
        _grp("Invoices", Invoice.objects.select_related("customer").filter(Q(invoice_number__icontains=q)), lambda o: (o.invoice_number, f"{o.customer.name} · {o.get_status_display()}", L("billing:invoice_detail", o.pk))),
        _grp("Payments", Payment.objects.select_related("customer").filter(Q(payment_number__icontains=q) | Q(transaction_reference__icontains=q) | Q(receipt_number__icontains=q)), lambda o: (o.payment_number, f"{o.customer.name} · {o.get_status_display()}", L("billing:payment_detail", o.pk))),
    ]
    return [g for g in groups if g]
