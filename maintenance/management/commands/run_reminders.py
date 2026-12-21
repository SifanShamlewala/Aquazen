from django.core.management.base import BaseCommand
from maintenance.services import process_reminders


class Command(BaseCommand):
    help = ("Scheduled processing: maintenance & warranty reminders (stage-based, never duplicated), today's job reminders, overdue invoices, failed-email retries. "
            "Run daily (cron / Windows Task Scheduler), e.g. `python manage.py run_reminders`.")

    def handle(self, *a, **kw):
        for k, v in process_reminders().items():
            self.stdout.write(f"{k}: {v}")
