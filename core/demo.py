"""Demo business data (PDF §36 item 16). Everything is created through the real services, so ledgers, invoices, warranties,
maintenance schedules and notifications are consistent. Safe to run once; skipped when sales already exist."""
from datetime import timedelta
from decimal import Decimal as D

from django.conf import settings
from django.utils import timezone

from accounts.models import Role, User
from accounts.services import create_user
from billing import services as billing
from billing.models import Invoice
from core.models import BusinessProfile, ContactEnquiry
from customers import services as cs
from customers.models import Customer
from inventory import services as inv
from inventory.models import Purchase
from machines.models import ROUnit
from masters.models import Product, ServiceMaster, Supplier
from sales import services as sales
from sales.models import Sale
from service import services as svc
from service.models import ServiceJob, ServiceRequest

PASSWORD = "project123"


def _p(name):
    return Product.objects.filter(name__icontains=name).first()


def _item(prod, qty, price=None, disc=0, tax=18):
    return {"product": prod, "quantity": D(qty), "unit_price": D(price if price is not None else prod.purchase_price), "discount": D(disc), "tax_rate": D(tax)}


def _sale_item(prod, qty, serials=(), disc=0):
    return {"product": prod, "quantity": D(qty), "discount": D(disc), "serials": list(serials)}


def _login_customer(name, email, mobile, city="Bengaluru", state="Karnataka", pin="560001", address="Demo address"):
    u = create_user(username=email, email=email, password=PASSWORD, role_code=Role.CUSTOMER, full_name=name, mobile=mobile, address=address, city=city, state=state, pincode=pin)
    return u, cs.attach_registered_user(u, name=name, mobile=mobile, address=address, city=city, state=state, pincode=pin)


def _run_job(job, tech, *, service_codes, parts=(), diagnosis="", work="", submit=True, complete=True, owner=None):
    svc.technician_action(job.pk, tech, "accept")
    svc.technician_action(job.pk, tech, "start")
    ids = [ServiceMaster.objects.get(code=c).pk for c in service_codes]
    svc.save_work(job.pk, tech, inspection_notes="Checked TDS, pressure and leaks.", diagnosis=diagnosis, work_performed=work, service_notes="Customer briefed on maintenance.",
                  completion_remarks="Work completed and tested.", service_ids=ids)
    for prod, qty, comp in parts:
        svc.add_spare_part(job.pk, tech, prod, D(qty), comp)
    svc.record_confirmation(job.pk, tech, mode="confirmed", name="Customer")
    if submit:
        svc.submit_for_review(job.pk, tech)
        svc.notify_submitted(ServiceJob.objects.get(pk=job.pk))
    if complete:
        j, rep = svc.complete_job(job.pk, user=owner)
        svc.notify_completed(j)
        return j
    return ServiceJob.objects.get(pk=job.pk)


def seed_business_data():
    if Sale.objects.exists():
        return "skipped (data already present)"
    prev_backend = settings.EMAIL_BACKEND
    settings.EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"   # keep the console quiet while seeding
    try:
        return _seed()
    finally:
        settings.EMAIL_BACKEND = prev_backend


def _seed():
    T = timezone.localdate()
    owner = User.objects.get(username="sifan")
    biz = BusinessProfile.get()
    biz.working_hours, biz.gstin, biz.business_email = "Mon-Sat, 9:00 AM - 7:00 PM", "29ABCDE1234F1Z5", "care@aquazen.local"
    biz.service_coverage = "Bengaluru and nearby areas (Whitefield, Jayanagar, Indiranagar, Electronic City, Yelahanka)."
    biz.save()

    # ---- people
    tech1 = User.objects.get(username="tech1")
    tech2 = create_user(username="tech2", email="tech2@aquazen.local", password=PASSWORD, role_code="technician", full_name="Suresh Babu", mobile="9000000012", city="Bengaluru", state="Karnataka", pincode="560011")
    tech3 = create_user(username="tech3", email="tech3@aquazen.local", password=PASSWORD, role_code="technician", full_name="Imran Khan", mobile="9000000013", city="Bengaluru", state="Karnataka", pincode="560034")
    anita, rahul, meena, joseph = (Customer.objects.get(mobile=m) for m in ("9000000003", "9811122233", "9822233344", "9833344455"))
    anita_user = anita.user
    priya_user, priya = _login_customer("Priya Nair", "priya@example.com", "9844400001", address="22 Lake View Apartments, Whitefield", pin="560066")
    karthik_user, karthik = _login_customer("Karthik Reddy", "karthik@example.com", "9844400002", address="7 Temple Road, Indiranagar", pin="560038")

    # ---- purchases / stock
    spare, clear = Supplier.objects.get(name="Spare Hub Traders"), Supplier.objects.get(name="Clearflow Distributors")
    p1 = inv.save_purchase(supplier=spare, purchase_date=T - timedelta(days=60), supplier_invoice_number="SH-1042", items=[_item(_p("RO Membrane"), 20, 550), _item(_p("Sediment Filter"), 50, 60)], user=owner)
    inv.confirm_purchase(p1.pk, owner); inv.record_supplier_payment(p1.pk, amount=p1.grand_total, method="cash", payment_date=T - timedelta(days=55), user=owner)
    p2 = inv.save_purchase(supplier=clear, purchase_date=T - timedelta(days=30), supplier_invoice_number="CF-7781", items=[_item(_p("Pure 7L"), 4, 9500), _item(_p("Pure Compact"), 3, 7000)], user=owner)
    inv.confirm_purchase(p2.pk, owner); inv.record_supplier_payment(p2.pk, amount=D("40000"), method="bank_transfer", payment_date=T - timedelta(days=28), reference="NEFT-55821", user=owner)
    p3 = inv.save_purchase(supplier=spare, purchase_date=T - timedelta(days=10), supplier_invoice_number="SH-1099", items=[_item(_p("UV Lamp"), 10, 180), _item(_p("Booster Pump"), 5, 700), _item(_p("SMPS"), 6, 350)], user=owner)
    inv.confirm_purchase(p3.pk, owner)
    smps_item = p3.items.get(product=_p("SMPS")); inv.create_purchase_return(p3.pk, quantities={smps_item.pk: D("1")}, return_date=T - timedelta(days=8), remarks="Faulty unit returned", user=owner)
    inv.save_purchase(supplier=spare, purchase_date=T, items=[_item(_p("Activated Carbon"), 20, 90)], remarks="Draft - awaiting supplier quote", user=owner)
    inv.create_adjustment(adj_type="damaged", adj_date=T - timedelta(days=5), reason="UV lamp broken during handling", items=[{"product": _p("UV Lamp"), "direction": "out", "quantity": D("1")}], user=owner)
    inv.create_adjustment(adj_type="correction", adj_date=T - timedelta(days=3), reason="Stock count correction", items=[{"product": _p("Sediment Filter"), "direction": "in", "quantity": D("2")}], user=owner)

    # ---- sales (aged so that the maintenance / warranty / payment screens have realistic content)
    pure, compact, max10, sedi = _p("Pure 7L"), _p("Pure Compact"), _p("Max 10L"), _p("Sediment Filter")
    def sale(customer, days_ago, items, *, install=False, inst_charge=0, deliv=0, pay=0, method="", disc=0):
        s = sales.save_sale(customer=customer, sale_date=T - timedelta(days=days_ago), items=items, installation_charges=D(inst_charge), delivery_charges=D(deliv), include_installation=install, user=owner)
        sale_, invoice, units = sales.confirm_sale(s.pk, user=owner, payment_amount=D(pay), payment_method=method)
        return sale_, invoice, units
    sA, invA, (uA,) = sale(anita, 200, [_sale_item(pure, 1, ["AP7-0001"], disc=500)], pay=11000, method="upi")
    invA.refresh_from_db(); billing.record_payment(invA.pk, amount=invA.outstanding, method="upi", payment_date=T - timedelta(days=199), user=owner) if invA.outstanding > 0 else None
    sB, invB, (uB,) = sale(rahul, 120, [_sale_item(compact, 1, ["AP5-0002"]), _sale_item(sedi, 2)], deliv=150, pay=5000, method="cash")
    sC, invC, (uC,) = sale(meena, 175, [_sale_item(max10, 1, ["HM10-0003"])], pay=19470, method="card")
    invC.refresh_from_db(); billing.record_payment(invC.pk, amount=invC.outstanding, method="card", payment_date=T - timedelta(days=174), user=owner) if invC.outstanding > 0 else None
    sD, invD, (uD,) = sale(joseph, 358, [_sale_item(pure, 1, ["AP7-0004"])], pay=14750, method="net_banking")
    invD.refresh_from_db(); billing.record_payment(invD.pk, amount=invD.outstanding, method="net_banking", payment_date=T - timedelta(days=357), user=owner) if invD.outstanding > 0 else None
    sE, invE, (uE,) = sale(priya, 0, [_sale_item(pure, 1, ["AP7-0005"])], install=True, inst_charge=600, deliv=0)
    sF, invF, (uF,) = sale(karthik, 3, [_sale_item(compact, 1, ["AP5-0006"])], install=True, inst_charge=500, pay=3000, method="upi")

    # ---- service: installation job in progress for Karthik (request created automatically by the sale)
    reqF = ServiceRequest.objects.get(ro_unit=uF, request_type="installation")
    jobF = svc.create_job(job_type="installation", customer=karthik, ro_unit=uF, technician=tech2, scheduled_date=T, scheduled_time=None, service_request=reqF, user=owner)
    svc.notify_job_assigned(jobF); svc.technician_action(jobF.pk, tech2, "accept"); svc.notify_tech_action(ServiceJob.objects.get(pk=jobF.pk), "accept")

    # ---- service: warranty repair for Anita (membrane) completed + zero-charge bill
    r1 = svc.create_request(customer=anita, ro_unit=uA, request_type="repair", problem_category="leakage", description="Water is leaking from the bottom of the purifier.", priority="high", source="customer", user=anita_user)
    svc.notify_request_created(r1); svc.decide_coverage(r1.pk, "warranty", user=owner, note="Within 12-month product warranty")
    j1 = svc.create_job(job_type="repair", customer=anita, ro_unit=uA, technician=tech1, scheduled_date=T, service_request=r1, user=owner); svc.notify_job_assigned(j1)
    j1 = _run_job(j1, tech1, service_codes=["SRV-REP"], parts=[(_p("RO Membrane"), 1, "RO Membrane")], diagnosis="Membrane housing seal worn; membrane choked.", work="Replaced RO membrane and seal, flushed system, leak test passed.", owner=owner)
    bill1 = billing.create_service_invoice(j1.pk, user=owner); billing.notify_invoice_generated(bill1)

    # ---- service: filter replacement for Rahul, billed, overdue, partially paid via MockGateway (+ failed + pending attempts)
    r2 = svc.create_request(customer=rahul, ro_unit=uB, request_type="filter_replacement", problem_category="maintenance", description="Routine filter change due.", source="admin", user=owner)
    j2 = svc.create_job(job_type="filter_replacement", customer=rahul, ro_unit=uB, technician=tech1, scheduled_date=T, service_request=r2, user=owner); svc.notify_job_assigned(j2)
    j2 = _run_job(j2, tech1, service_codes=["SRV-FILT"], parts=[(sedi, 1, "Sediment Filter"), (_p("Post-Carbon"), 1, "Post-Carbon Filter")], work="Replaced sediment and post-carbon filters, sanitised tank.", owner=owner)
    bill2 = billing.create_service_invoice(j2.pk, user=owner); billing.notify_invoice_generated(bill2)
    Invoice.objects.filter(pk=bill2.pk).update(invoice_date=T - timedelta(days=20), due_date=T - timedelta(days=13)); billing.mark_overdue_invoices(); bill2.refresh_from_db()
    for amt, scenario in ((D("300"), "failed"), (D("400"), "success"), (D("100"), "pending")):
        pay = billing.gateway_payment(bill2.pk, amount=amt, scenario=scenario, user=rahul.user or owner) if True else None
        billing.notify_payment(pay)
        if scenario == "success":
            bill2.refresh_from_db()

    # ---- service: other states for the dashboards
    r3 = svc.create_request(customer=meena, ro_unit=uC, request_type="repair", problem_category="low_flow", description="Very low water flow since last week.", priority="normal", source="admin", user=owner)
    svc.decide_coverage(r3.pk, "warranty", user=owner, note="Under 18-month warranty")
    j3 = svc.create_job(job_type="repair", customer=meena, ro_unit=uC, technician=tech3, scheduled_date=T, service_request=r3, user=owner); svc.notify_job_assigned(j3)
    svc.technician_action(j3.pk, tech3, "accept"); svc.technician_action(j3.pk, tech3, "start")
    svc.save_work(j3.pk, tech3, inspection_notes="Pressure low at inlet.", diagnosis="Booster pump weak", work_performed="", service_notes="Pump to be replaced", completion_remarks="", service_ids=[])
    svc.add_spare_part(j3.pk, tech3, _p("Booster Pump"), D("1"), "")

    r4 = svc.create_request(customer=joseph, ro_unit=uD, request_type="filter_replacement", problem_category="maintenance", description="Annual filter change.", source="admin", user=owner)
    j4 = svc.create_job(job_type="filter_replacement", customer=joseph, ro_unit=uD, technician=tech1, scheduled_date=T, service_request=r4, user=owner); svc.notify_job_assigned(j4)
    _run_job(j4, tech1, service_codes=["SRV-FILT"], parts=[(_p("Activated Carbon"), 1, "Activated Carbon Filter")], work="Replaced carbon filter, flushed membrane.", complete=False, owner=owner)   # waits for owner review

    r5 = svc.create_request(customer=anita, ro_unit=uA, request_type="general_service", problem_category="noise", description="Making a humming noise at night.", priority="low", preferred_date=T + timedelta(days=3), source="customer", user=anita_user)
    svc.notify_request_created(r5)
    r6 = svc.create_request(customer=rahul, ro_unit=uB, request_type="inspection", problem_category="taste_smell", description="Water tastes slightly different.", source="admin", user=owner)
    svc.set_request_status(r6.pk, "under_review", user=owner); svc.set_request_status(r6.pk, "approved", user=owner); svc.notify_request_status(ServiceRequest.objects.get(pk=r6.pk), "approved")

    # ---- misc
    ContactEnquiry.objects.create(name="Vikram Singh", email="vikram@example.com", mobile="9876501234", subject="AMC plans", message="Do you offer annual maintenance contracts for a 10L purifier?")
    ContactEnquiry.objects.create(name="Lakshmi Devi", email="lakshmi@example.com", subject="Service in Yelahanka", message="Do you cover Yelahanka for installation?")
    for s_, inv_ in ((sA, invA), (sB, invB), (sC, invC), (sD, invD), (sE, invE), (sF, invF)):
        billing.notify_invoice_generated(inv_)
    from maintenance.services import process_reminders
    out = process_reminders()
    return f"created: 6 sales, 4 purchases, {Invoice.objects.count()} invoices, {ServiceRequest.objects.count()} requests, {ServiceJob.objects.count()} jobs; reminders {out['maintenance_sent']}m/{out['warranty_sent']}w/{out['overdue_sent']}o"
