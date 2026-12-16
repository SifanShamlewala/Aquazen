# Aquazen – Logical Schema (Phase 1 deliverable)
Conventions: `Decimal(12,2)` money; `created_at/updated_at` on all; masters use `is_active` (no hard delete); FK `on_delete=PROTECT` for anything referenced by history; numbers from `core.numbering`.

## Built (Day 1)
- **core**: `NumberSequence(key, year, last_value; unique key+year)`, `BusinessProfile(singleton)`
- **accounts**: `Role(code)`, `User(role FK, email uq, mobile uq-null, lockout fields)`, `UserProfile(user 1:1, full_name, employee_code TEC-, address…)`, `PasswordResetOTP(user, otp_hash, expires_at, attempts, is_used)`
- **audit**: `AuditLog(user, username, role, module, action, record_ref, previous_values, updated_values, ip, remarks, timestamp)` – immutable
- **notifications**: `Notification(user, title, message, type, related_module/id/ref, is_read, delivery_status, dedupe_key; uq user+dedupe_key)`, `EmailDeliveryLog(to, subject, body, status, attempts, next_retry_at, is_retryable)`

## Planned
- **masters**: `ROBrand`, `ROModel(brand, type, technology, tank, warranty_months, filter_interval_days)`, `ProductCategory`, `Unit`, `Product(code uq PRD-, category, brand, unit, type, purchase_price, selling_price, tax_rate, opening/min/reorder/current_stock, supplier)`, `ServiceMaster(code, charge, duration, applicable_types, maintenance_interval)`, `Supplier`, `ComponentType(name, product, interval_days, applicable_models M2M)`
- **customers**: `Customer(CUS-, name, mobile, email, alt, address…, user 1:1 optional, status)`, `ContactEnquiry`
- **inventory**: `Purchase/PurchaseItem(status draft/confirmed/cancelled, stock_posted flag)`, `SupplierPayment`, `StockTransaction(STK-, product, type, ref_type, ref_no, qty_in, qty_out, prev_balance, new_balance, created_by)` (append-only), `StockAdjustment/Item`, `StockReservation`
- **sales**: `Sale/SaleItem(serial_no)`, links to `Invoice`
- **machines**: `ROUnit(AQU-UNIT-, customer, model, serial uq, status, dates)`, `ROUnitComponent`, `Warranty(WAR-, unit, product, type, start, end)`, `MachineServiceHistory`
- **service**: `ServiceRequest(SR-)`, `ServiceJob(JOB-)`, `JobAssignment`, `JobStatusHistory(from, to, by, at)`, `JobServiceItem`, `JobSparePart(qty, reserved/issued)`, `ServiceCompletionReport`, `JobPhoto`
- **maintenance**: `MaintenanceSchedule(MNT-)`, `MaintenanceReminder(uq schedule+stage)`, `WarrantyReminder(uq warranty+stage)`, `ComponentReplacementHistory`
- **billing**: `Invoice(INV-, type sale|service, status)`, `InvoiceItem`, `Payment(PAY-)`, `PaymentTransaction(txn ref, gateway response)`, `PaymentAllocation`, `CreditNote`

## Status workflows (enforced in services)
- ServiceRequest: New→Under Review→Approved→Assigned→In Progress⇄Waiting (Customer/Spare Parts)→Completed; Cancelled/Rejected from early states.
- Job: Assigned→Accepted→In Progress⇄On Hold/Waiting→Submitted for Review→Completed | Rejected for Rework→In Progress; Cancelled.
- Invoice: Draft→Issued→Partially Paid→Paid; Overdue (derived); Cancelled (controlled, credit note).
- Stock: spare-part consumption submitted by technician = reservation only; stock issued exactly once on owner approval (idempotent flag).
