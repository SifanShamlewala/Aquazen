# Aquazen – Setup & Operations Guide

## 1. Requirements
- Python 3.11 or newer (developed and tested on 3.12)
- Internet access in the browser for the Bootstrap, Bootstrap Icons and Chart.js files (loaded from a CDN, as agreed). The server itself makes no external calls.
- Nothing else: database is SQLite, PDFs use xhtml2pdf, Excel uses openpyxl.

## 2. Install and run (development)
```
cd aquazen
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate            # creates db.sqlite3 and all tables
python manage.py seed_demo          # roles, owner, masters, and demo business data
python manage.py runserver
```
Open http://127.0.0.1:8000/

`seed_demo` is safe to run again (it skips data that already exists). To start with an empty business instead of demo data, run `migrate` only and then create the first owner:
```
python manage.py shell -c "from accounts.services import create_user; create_user(username='owner', email='owner@yourbusiness.com', password='ChangeMe12345', role_code='owner', full_name='Owner', mobile='9XXXXXXXXX')"
```
(then sign in and set up Business Settings, units, categories, services, brands, models, products and suppliers).

## 3. Demo logins (password for all: `project123`)
| Role | Login | Notes |
|---|---|---|
| Business Owner | `sifan` | full administration |
| Technicians | `tech1` (Ravi Kumar), `tech2` (Suresh Babu), `tech3` (Imran Khan) | each has different jobs |
| Customers | `customer1` (Anita Sharma), `priya@example.com`, `karthik@example.com` | login accepts username, email or mobile |

Change these passwords before any real use.

## 4. Configuration (Owner → Business Settings)
Business name, logo, address, GSTIN, working hours, map URL, currency, invoice prefix, default tax rate, upload limit, reminder days (maintenance and warranty, default `30,15,7,0`), and email (SMTP).

### Email
- By default emails are printed in the terminal running `runserver` (console backend) – this is how you read OTP codes during development.
- To send real email, enter SMTP host, port, username, password (stored encrypted), TLS and from-address in Business Settings and press **Send test email**.
- Failed emails are retried automatically (back-off, max 5 attempts) by the scheduled command below, or manually from **Notification Management → Email Log**. OTP emails are never stored or retried.

### Scheduled reminders (important)
There is no background worker. One command does all time-based work (maintenance and warranty reminders, today's job reminders, overdue invoices, failed-email retries) and is safe to run as often as you like:
```
python manage.py run_reminders
```
Run it daily, for example:
- Linux/macOS cron: `0 8 * * * cd /path/to/aquazen && /path/to/venv/bin/python manage.py run_reminders`
- Windows Task Scheduler: action `venv\Scripts\python.exe`, arguments `manage.py run_reminders`, start in the project folder.

The owner can also press **Run reminders now** on the Maintenance page.

## 5. Production notes
- Set environment variables: `AQUAZEN_SECRET_KEY` (long random value – it also protects stored SMTP passwords), `AQUAZEN_DEBUG=0`, `AQUAZEN_ALLOWED_HOSTS=your.domain`.
- Serve over HTTPS (cookies become `Secure` automatically when DEBUG is off). Run `python manage.py collectstatic` and serve `staticfiles/` and `media/` from your web server; **never** serve `private_media/` (invoices' source data, service photos) – the application serves those only after permission checks.
- Run with a WSGI server (e.g. gunicorn/waitress) behind nginx/IIS. SQLite is fine for a small dealer; keep one application process or a small number of workers.
- Backups: copy `db.sqlite3`, `media/` and `private_media/` together (stop writes or use SQLite's backup command).
- Health check after deployment: `python manage.py check_stock_integrity` (ledger must equal stock balances) and `python manage.py test`.

## 6. Useful commands
| Command | Purpose |
|---|---|
| `python manage.py run_reminders` | scheduled reminders, overdue marking, email retry |
| `python manage.py retry_failed_emails` | retry due failed emails only |
| `python manage.py check_stock_integrity` | verify stock ledger = product balances |
| `python manage.py seed_demo` | roles, owner, masters, demo data |
| `python manage.py test` | full automated test-suite (234 tests) |

## 7. Project layout
`config/` settings & URLs · `core/` numbering, RBAC, listing helper, settings, public site, demo data · `accounts/` users, OTP, profile · `masters/` brands, models, products, services, suppliers · `customers/` · `inventory/` purchases, ledger, adjustments, reservations · `sales/` · `machines/` RO units & warranties · `service/` requests, jobs, technician portal · `maintenance/` components, schedules, reminders, warranty management · `billing/` invoices, payments, MockGateway, receipts · `portal/` customer portal · `reports/` reports & charts · `notifications/` · `audit/` · `templates/`, `static/`, `docs/`.
Business rules live in each app's `services.py`; views are thin.

## 8. Troubleshooting
- *Pages look unstyled*: the browser cannot reach the CDN (Bootstrap/Chart.js). Check internet access.
- *No OTP email*: look in the `runserver` terminal (console backend) or configure SMTP.
- *"Database is locked"*: another process is writing; retry. Only one `runserver` should use the file.
- *Reminders not arriving*: the scheduled command is not running (see section 4).
