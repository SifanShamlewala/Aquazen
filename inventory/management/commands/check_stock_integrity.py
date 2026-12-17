from django.core.management.base import BaseCommand, CommandError
from inventory.services import check_integrity


class Command(BaseCommand):
    help = "Verify that every product's ledger movements add up to its current stock."

    def handle(self, *a, **kw):
        bad = check_integrity()
        if bad:
            raise CommandError("Mismatch: " + "; ".join(f"{c}: ledger {l} vs stock {s}" for c, l, s in bad))
        self.stdout.write(self.style.SUCCESS("Stock ledger is consistent with product balances."))
