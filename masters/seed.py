"""Idempotent master/demo data used by `manage.py seed_demo`."""
from decimal import Decimal as D

from core.numbering import next_number
from customers import services as cs
from customers.models import Customer

from .models import Product, ProductCategory, ROBrand, ROModel, ServiceMaster, Supplier, Unit

CATEGORIES = ["Complete RO Systems", "RO Membranes", "Sediment Filters", "Carbon Filters", "Pre-Filters", "Post-Carbon Filters", "UV Lamps", "Pumps",
              "SMPS / Power Supplies", "Valves and Connectors", "Other Spare Parts"]
UNITS = ["Piece", "Set", "Unit", "Litre", "Pack", "Box"]
SERVICES = [  # name, code, charge, minutes, interval_days, description
    ("RO Installation", "SRV-INST", 500, 90, 180, "Complete installation, plumbing and commissioning of your new RO purifier."),
    ("General Service", "SRV-GEN", 400, 60, 180, "Routine cleaning, sanitisation and performance check."),
    ("RO Repair", "SRV-REP", 350, 75, None, "Diagnosis and repair of RO purifier faults."),
    ("Filter Replacement", "SRV-FILT", 250, 45, 180, "Replacement of sediment, carbon and post-carbon filters."),
    ("Membrane Replacement", "SRV-MEMB", 450, 60, 540, "RO membrane replacement and flushing."),
    ("Pump Replacement", "SRV-PUMP", 400, 60, None, "Booster pump replacement and pressure calibration."),
    ("Water Leakage Repair", "SRV-LEAK", 300, 60, None, "Locate and fix leakage in tubing, fittings or housings."),
    ("RO Inspection", "SRV-INSP", 200, 30, None, "Complete inspection with TDS and flow check."),
    ("Preventive Maintenance", "SRV-PM", 350, 60, 180, "Scheduled preventive maintenance visit."),
]


def seed_masters():
    cats = {n: ProductCategory.objects.get_or_create(name=n)[0] for n in CATEGORIES}
    units = {n: Unit.objects.get_or_create(name=n)[0] for n in UNITS}
    for n, code, ch, mins, interval, desc in SERVICES:
        ServiceMaster.objects.get_or_create(code=code, defaults=dict(name=n, standard_charge=ch, estimated_duration_minutes=mins,
                                                                     default_maintenance_interval_days=interval, description=desc))
    if ROBrand.objects.exists():
        return
    aqp = ROBrand.objects.create(name="AquaPure", description="Domestic RO purifiers", contact_info="support@aquapure.example")
    hyd = ROBrand.objects.create(name="HydroMax", description="RO + UV + UF systems", contact_info="care@hydromax.example")
    m1 = ROModel.objects.create(brand=aqp, name="Pure 7L", model_number="AP-RO7", ro_type="ro_uv", tank_capacity=7, purification_technology="RO + UV + TDS control", warranty_months=12, filter_interval_days=180)
    m2 = ROModel.objects.create(brand=aqp, name="Pure Compact", model_number="AP-RO5", ro_type="domestic_ro", tank_capacity=5, purification_technology="RO", warranty_months=12, filter_interval_days=180)
    m3 = ROModel.objects.create(brand=hyd, name="Max 10L", model_number="HM-UVUF10", ro_type="ro_uv_uf", tank_capacity=10, purification_technology="RO + UV + UF", warranty_months=18, filter_interval_days=150)
    s1 = Supplier.objects.create(name="Clearflow Distributors", contact_person="Mohan Rao", mobile="9845012345", email="sales@clearflow.example", address="Industrial Estate, Bengaluru", gstin="29ABCDE1234F1Z5")
    s2 = Supplier.objects.create(name="Spare Hub Traders", contact_person="Priya Nair", mobile="9845054321", email="orders@sparehub.example", address="Chickpet, Bengaluru")
    P = lambda name, cat, typ, unit, buy, sell, op, mn, ro, sup, brand=None, model=None: Product.objects.create(ro_model=model, 
        name=name, code=next_number("product"), category=cats[cat], product_type=typ, unit=units[unit], purchase_price=D(buy), selling_price=D(sell),
        opening_stock=D(op), current_stock=D(op), min_stock_level=D(mn), reorder_level=D(ro), supplier=sup, brand=brand)
    P("AquaPure Pure 7L RO+UV Purifier", "Complete RO Systems", "complete_unit", "Unit", 9500, 12500, 6, 2, 3, s1, aqp, m1)
    P("AquaPure Pure Compact RO Purifier", "Complete RO Systems", "complete_unit", "Unit", 7000, 9500, 4, 2, 3, s1, aqp, m2)
    P("HydroMax Max 10L RO+UV+UF Purifier", "Complete RO Systems", "complete_unit", "Unit", 12500, 16500, 3, 1, 2, s1, hyd, m3)
    P("RO Membrane 75 GPD", "RO Membranes", "spare_part", "Piece", 550, 900, 20, 5, 8, s2)
    P("Sediment Filter 10 inch", "Sediment Filters", "filter", "Piece", 60, 150, 40, 10, 15, s2)
    P("Activated Carbon Filter", "Carbon Filters", "filter", "Piece", 90, 220, 3, 8, 12, s2)
    P("Post-Carbon Filter (inline)", "Post-Carbon Filters", "filter", "Piece", 70, 180, 25, 8, 12, s2)
    P("UV Lamp 11W", "UV Lamps", "spare_part", "Piece", 180, 400, 12, 4, 6, s2)
    P("Booster Pump 24V", "Pumps", "spare_part", "Piece", 700, 1200, 8, 3, 4, s2)
    P("SMPS 24V 1.5A", "SMPS / Power Supplies", "spare_part", "Piece", 350, 650, 0, 3, 5, s2)
    P("Solenoid Valve 24V", "Valves and Connectors", "spare_part", "Piece", 120, 300, 15, 5, 8, s2)
    P("Pipe 1/4 inch (white)", "Other Spare Parts", "consumable", "Litre", 15, 35, 50, 10, 20, s2)


def seed_customers():
    rows = [("Anita Sharma", "9000000003", "customer1@aquazen.local", "12 MG Road", "Bengaluru", "Karnataka", "560001"),
            ("Rahul Verma", "9811122233", "rahul.verma@example.com", "45 Brigade Layout", "Bengaluru", "Karnataka", "560034"),
            ("Meena Iyer", "9822233344", None, "8 Temple Street, Jayanagar", "Bengaluru", "Karnataka", "560011"),
            ("Joseph Thomas", "9833344455", "joseph.t@example.com", "21 Lake Road, Kochi", "Kochi", "Kerala", "682001")]
    for n, m, e, a, c, s, p in rows:
        if not Customer.objects.filter(mobile=m).exists():
            cs.create_customer(name=n, mobile=m, email=e, address=a, city=c, state=s, pincode=p)
