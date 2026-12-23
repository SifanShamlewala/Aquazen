# Aquazen – User Guide for the Business Owner

Sign in at `/accounts/login/` (username, email or mobile). You land on the **Admin Dashboard**.

## 1. Dashboard
Cards (customers, technicians, products, spare parts, inventory value, low stock, units, sales, revenue, requests, jobs, upcoming filter changes, expiring warranties, pending payments, outstanding amount), **business charts** (change the date range at the top of the chart block), and lists: low-stock alerts, recent sales, recent service requests, **pending technician assignments**, recently completed jobs, upcoming filter replacements, warranty expirations, recent payments, notifications and quick-action buttons. Use the **search box** in the header to find a customer, machine, invoice, job, etc. by name, number, serial or mobile.

## 2. One-time setup
1. **Business Settings** – business details, logo, tax, invoice prefix, reminder days, SMTP (then *Send test email*).
2. **Masters** – Brands → RO Models (warranty months and default filter interval) → Categories → Units → **Services** (price list; "Show on website" publishes it on the public Services page) → Suppliers → **Products** (a *Complete RO Unit* product must have its RO model selected) → **Filters & Components** (each filter, its replacement product, standard interval, optional per-model interval and component warranty).
3. **Users / Technicians** – create technician accounts (Technician ID is generated). Deactivate instead of deleting.

## 3. Daily work
### Customers
*Customers → Add customer* (optionally create a portal login). Search by name, ID, mobile, email or address. A customer page shows machines, purchases, invoices, requests, warranties, upcoming maintenance and notifications. Customers can also self-register; a walk-in customer with the same mobile number is linked automatically.

### Buying stock
*Purchases → New purchase*: choose supplier, add items (quantity, rate, discount, tax). Save as **draft**, then **Confirm** – stock is added once and the purchase becomes read-only. Record supplier payments (partial allowed) and **purchase returns** from the purchase page. Fix stock mistakes with *Stock Adjustments* (damaged, correction, customer return) – every change is a permanent ledger entry. *Inventory* shows valuation and low-stock alerts; *Stock Ledger* shows every movement.

### Selling
*Sales → New sale*: pick customer, products (prices come from the product master), discounts, installation/delivery charges, serial numbers for each purifier. Save as draft, then **Confirm** (optionally with the payment received): this issues the invoice, deducts stock, registers each machine with its warranty and – if installation is included – creates an installation request. Download or print the invoice from the sale or *Invoices*.

### Machines & warranties
*RO Units*: every purifier with owner, serial, installation, warranty, components, requests, jobs and history. Register old machines manually, change status (reason needed to deactivate), transfer ownership (history kept), approve machines customers registered themselves. *Warranties*: filter by status, add/void/edit.

### Service
1. **Service Requests** (from customers or created by you). Open one → check the warranty panel → for repairs, record **Warranty-eligible** or **Paid** (warranty option only works while the warranty is active) → **Create job & assign technician**. *Technician Assignment* lists requests waiting for a technician and each technician's workload.
2. **Service Jobs**: change date/priority, reassign, cancel (reason needed). Technicians and customers are notified automatically.
3. **Review**: when a technician submits a job, open it → **Approve & complete** (spare parts are issued from stock exactly once, the completion report is created; an installation job activates the machine and starts the warranty) or **Send back for rework** with a note.
4. **Bill**: on a completed job press **Generate service bill**. Services and parts are priced from the masters; change a price only with a reason (it is audited). Warranty repairs are billed at zero. Issued invoices are never edited – use a **credit note**, or cancel and reissue a service invoice that has no payments.

### Maintenance
*Maintenance* lists every upcoming/overdue filter or component change (Overdue, Today, 7, 15, 30 days, Future). **Create job** straight from a schedule, change a due date (reason needed), or override a machine's interval on the RO Unit page. Reminders go out automatically (see Setup guide – `run_reminders`).

### Payments
*Payments* shows every payment. Cash/UPI/card/net-banking are recorded on the invoice page (simulated – no real processing). Customers pay online through the **MockGateway** (simulation): success updates the balance, failed does not, **pending** payments wait for you – open the payment and mark it successful or failed. Receipts are PDFs.

### Reports & exports
*Reports* has 45 reports in seven groups. Choose filters, then **Print**, **PDF** or **Excel**. Totals always cover all rows.

### Notifications & email
*Notification Management* lists every notification; *Email Log* shows delivery status and lets you retry; *Email Templates* lets you change the wording of each email type (use placeholders such as `{name}`, `{message}`).

### Audit log
*Audit Logs* records logins, failed logins, price changes, stock adjustments, assignments, status changes, invoices, payments and more – with who, when, and old/new values. It cannot be edited or deleted.

## 4. Good habits
Confirm purchases and sales promptly; keep product minimum stock levels filled in (drives alerts); decide warranty coverage carefully; run `run_reminders` daily; back up the database weekly.
