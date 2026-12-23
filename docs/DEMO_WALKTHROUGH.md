# Aquazen – Final Demonstration Script (≈ 30 minutes)

Prepare: fresh database, `python manage.py migrate && python manage.py seed_demo && python manage.py runserver`. All passwords `project123`. Keep a second browser window (or private window) for the other role.

## Part 1 – Public website and sign-up 
1. Open `/`: hero, services (from the Service Master), features, how it works, coverage, contact. Visit About, Services, How It Works, Contact; send an enquiry.
2. *Create customer account*: register "Demo User". Show validation (weak password, duplicate email/mobile).
3. *Forgot password*: request OTP, read the 6-digit code from the terminal, set a new password.

## Part 2 – Owner overview  – login `sifan`
4. Dashboard: cards, charts (change the date range), low-stock list, pending technician assignments, expiring warranties, overdue maintenance, recent payments. Use the header **search** (e.g. "Rahul", "AP5-0002").
5. Masters: open Products (stock filter "Low"), Services, Filters & Components. Show Customers (search/filter/sort/pagination) and a customer's profile.
6. Inventory: purchase list → open a confirmed purchase (payments, return, stock movements) → Stock Ledger → Inventory dashboard.

## Part 3 – Workflow A: sale, installation, payment 
7. *Sales → New sale*: customer **Priya Nair**, product "Pure 7L", serial `DEMO-001`, installation charge, tick *Installation included*. Save draft → **Confirm** with a part payment. Show the invoice PDF, stock decreased, RO unit created with warranty **Not Started**.
8. *Service Requests*: the installation request is waiting → **Create job & assign** to `tech2`.
9. Window 2 – login `tech2`: dashboard → open the job → Accept → Start → record work, services, a spare part, a photo, customer confirmation → **Submit**.
10. Owner: open the job → **Approve & complete**. Show: machine Active, warranty Active, installed components and the first maintenance schedule, completion report (HTML/PDF), stock issued once.
11. Window 2 – login `priya@example.com`: dashboard, My RO Units, Maintenance Schedule, Invoices. **Pay now**: try *failed* (balance unchanged), *pending* (second payment blocked), then owner resolves the pending payment; pay the rest with *success*; download receipt.

## Part 4 – Workflow B: warranty repair and billing 
12. Login `customer1` (Anita): **Book a Service** (repair) with a photo.
13. Owner: request → warranty panel → **Warranty-eligible** → create job for `tech1` → (tech completes with a membrane) → approve → **Generate service bill**: zero charge, paid. Show component replaced and the new maintenance date.
14. Open the pre-seeded filter-replacement bill for **Rahul Verma** (overdue, part-paid): it shows a priced service bill, a failed, a successful and a pending MockGateway payment; issue a small **credit note** and show the outstanding amount change.

## Part 5 – Maintenance, reminders and reports 
15. *Maintenance*: tabs Overdue / 7 / 15 / 30; press **Run reminders now** twice – customers receive reminders once (see Notification Management).
16. *Reports*: Payment Collection (filter by method), Stock Valuation, Outstanding Payments → **PDF** and **Excel** → show totals equal the pages. *Audit Logs*: show price change, stock adjustment, status changes.
17. *Business Settings*: reminder days, SMTP, numbering table; *Email Templates*: edit the Payment template and preview.

## Part 6 – Security spot checks 
18. As a customer, paste another customer's invoice or unit URL → "not found". As a technician, open `/customers/` → access denied. Try opening the dashboard after the owner deactivates the user → signed out.

Close by running `python manage.py test` (234 tests) and `python manage.py check_stock_integrity`.
