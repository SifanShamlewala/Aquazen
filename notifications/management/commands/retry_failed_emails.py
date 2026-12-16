from django.core.management.base import BaseCommand
from notifications.services import retry_failed_emails


class Command(BaseCommand):
    help = "Retry failed email deliveries that are due (exponential back-off, max 5 attempts)."

    def handle(self, *a, **kw):
        tried, ok = retry_failed_emails()
        self.stdout.write(f"Retried {tried} email(s); {ok} delivered.")
