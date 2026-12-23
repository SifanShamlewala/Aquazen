"""Creates roles, the owner account and demo logins. Safe to re-run. Later phases extend this with demo business data."""
from django.core.management.base import BaseCommand

from accounts.models import Role, User
from accounts.services import create_user
from core.models import BusinessProfile

PASSWORD = "project123"


class Command(BaseCommand):
    help = "Seed roles, owner (sifan) and demo technician/customer accounts."

    def handle(self, *a, **kw):
        for code in Role.NAMES:
            Role.for_code(code)
        biz = BusinessProfile.get()
        if not biz.contact_number:
            biz.address, biz.city, biz.state, biz.pincode = "12 Lake View Road", "Bengaluru", "Karnataka", "560001"
            biz.contact_number, biz.business_email = "9876543210", "contact@aquazen.local"
            biz.save()
        demo = [("sifan", "sifan@aquazen.local", "owner", "Sifan (Owner)", "9000000001"),
                ("tech1", "tech1@aquazen.local", "technician", "Ravi Kumar", "9000000002"),
                ("customer1", "customer1@aquazen.local", "customer", "Anita Sharma", "9000000003")]
        for username, email, role, name, mobile in demo:
            if User.objects.filter(username=username).exists():
                self.stdout.write(f"exists: {username}")
                continue
            create_user(username=username, email=email, password=PASSWORD, role_code=role, full_name=name, mobile=mobile,
                        address="Demo address", city="Bengaluru", state="Karnataka", pincode="560001")
            self.stdout.write(self.style.SUCCESS(f"created: {username} ({role})"))
        from customers.services import customer_for_user
        from customers.models import Customer
        for u in User.objects.filter(role__code="customer"):
            customer_for_user(u)
        # link demo login to the seeded customer record (same mobile) is handled by customer_for_user above
        from masters.seed import seed_customers, seed_masters
        seed_masters()
        seed_customers()
        from inventory.services import sync_opening_ledger
        sync_opening_ledger()
        from maintenance.seed import seed_components
        seed_components()
        from core.demo import seed_business_data
        self.stdout.write(seed_business_data())
