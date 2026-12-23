"""Sidebar menus per role. Items whose URL name does not exist yet are hidden automatically,
so the menu never shows dead links while modules are still being built."""
from django.urls import NoReverseMatch, reverse

OWNER_MENU = [
    ("Overview", [("Dashboard", "core:admin_dashboard", "speedometer2")]),
    ("Masters", [
        ("Brands", "masters:brand_list", "tags"), ("RO Models", "masters:model_list", "diagram-3"),
        ("Categories", "masters:category_list", "collection"), ("Products", "masters:product_list", "box-seam"),
        ("Units", "masters:unit_list", "rulers"), ("Filters & Components", "maintenance:component_list", "funnel"), ("Services", "masters:service_list", "tools"),
        ("Suppliers", "masters:supplier_list", "truck")]),
    ("People", [
        ("Customers", "customers:customer_list", "people"), ("Technicians", "accounts:technician_list", "person-gear"),
        ("Users", "accounts:user_list", "person-lock")]),
    ("Inventory", [
        ("Purchases", "inventory:purchase_list", "cart-plus"), ("Inventory", "inventory:inventory_dashboard", "boxes"),
        ("Stock Ledger", "inventory:ledger", "journal-text"), ("Stock Adjustments", "inventory:adjustment_list", "sliders")]),
    ("Sales", [("Sales", "sales:sale_list", "bag-check"), ("RO Units", "machines:unit_list", "droplet-half")]),
    ("Service", [
        ("Service Requests", "service:request_list", "inbox"), ("Service Jobs", "service:job_list", "wrench-adjustable"),
        ("Technician Assignment", "service:assignment", "person-check"),
        ("Maintenance", "maintenance:schedule_list", "calendar-check"), ("Warranties", "maintenance:warranty_list", "shield-check")]),
    ("Billing", [("Invoices", "billing:invoice_list", "receipt"), ("Payments", "billing:payment_list", "cash-coin")]),
    ("System", [
        ("Notifications", "notifications:list", "bell"), ("Notification Management", "notifications:manage", "bell-fill"), ("Email Templates", "notifications:templates", "envelope-paper"), ("Email Log", "notifications:email_log", "envelope-check"), ("Reports", "reports:index", "graph-up"),
        ("Enquiries", "core:enquiry_list", "chat-left-text"), ("Audit Logs", "audit:list", "shield-lock"), ("Business Settings", "core:settings", "gear"),
        ("My Profile", "accounts:profile", "person-circle")]),
]

TECHNICIAN_MENU = [
    ("Overview", [("Dashboard", "core:technician_dashboard", "speedometer2")]),
    ("Work", [("My Assigned Jobs", "service:my_jobs", "wrench-adjustable"), ("Job History", "service:my_job_history", "clock-history"),
              ("Completion Reports", "service:my_reports", "file-earmark-check")]),
    ("Account", [("Notifications", "notifications:list", "bell"), ("My Profile", "accounts:profile", "person-circle")]),
]

CUSTOMER_MENU = [
    ("Overview", [("Dashboard", "core:customer_dashboard", "speedometer2")]),
    ("My Machines", [("My RO Units", "portal:units", "droplet-half"), ("Register My Machine", "portal:unit_register", "plus-square"), ("Maintenance Schedule", "portal:maintenance", "calendar-check"),
                     ("Warranty Details", "portal:warranties", "shield-check")]),
    ("Service", [("Book a Service", "portal:book_service", "plus-circle"), ("My Service Requests", "portal:requests", "inbox"),
                 ("My Service History", "portal:history", "clock-history")]),
    ("Billing", [("My Purchases", "portal:purchases", "bag-check"), ("My Invoices", "portal:invoices", "receipt"),
                 ("My Payments & History", "portal:payments", "cash-coin")]),
    ("Account", [("Notifications", "notifications:list", "bell"), ("My Profile", "accounts:profile", "person-circle")]),
]

MENUS = {"owner": OWNER_MENU, "technician": TECHNICIAN_MENU, "customer": CUSTOMER_MENU}


def build_menu(user, path):
    groups = []
    for title, items in MENUS.get(getattr(user, "role_code", None), []):
        out = []
        for label, name, icon in items:
            try:
                url = reverse(name)
            except NoReverseMatch:
                continue
            is_dash = name.endswith("_dashboard") and ":" in name and name.startswith("core:")
            active = path == url if is_dash else path.startswith(url)
            out.append({"label": label, "url": url, "icon": icon, "active": active})
        if out:
            groups.append({"title": title, "items": out})
    return groups
