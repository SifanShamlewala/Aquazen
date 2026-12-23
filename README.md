# Aquazen – RO Business & Service Management (Django)

Complete business platform for a small RO water-purifier dealer: sales, installation, inventory, technicians, repairs, filter-replacement reminders, warranties, billing, payments, customer portal, reports. (AI/ML intentionally excluded.)

**Documentation:** `docs/SETUP.md` · `docs/USER_GUIDE_OWNER.md` · `docs/USER_GUIDE_TECHNICIAN.md` · `docs/USER_GUIDE_CUSTOMER.md` · `docs/TESTING.md` · `docs/ACCEPTANCE_CHECKLIST.md` · `docs/DEMO_WALKTHROUGH.md` · `docs/SCHEMA.md` · `PROJECT_TRACKER.md`

## Setup
```
python -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```
Open http://127.0.0.1:8000 · Owner login `sifan` / `project123` (demo: `tech1`, `customer1`, same password).
Emails print to the console by default; configure SMTP in **Business Settings**.
Tests: `python manage.py test` · Retry failed emails: `python manage.py retry_failed_emails`
Production: set `AQUAZEN_SECRET_KEY`, `AQUAZEN_DEBUG=0`, `AQUAZEN_ALLOWED_HOSTS`.
See `PROJECT_TRACKER.md` for status and `docs/SCHEMA.md` for design.

## Scheduled reminders
Reminders (maintenance, warranty, today's jobs), overdue-invoice marking and failed-email retries run from one command.
Schedule it daily, e.g. cron `0 8 * * * cd /path/to/aquazen && python manage.py run_reminders`, or Windows Task Scheduler.
The owner can also press **Run reminders now** on the Maintenance page. The command is safe to run any number of times.
