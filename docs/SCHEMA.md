# Aquazen – Database Schema (generated from the models)

Conventions: money = `Decimal(12–14,2)`; masters use `is_active` (never hard-deleted); financial/ledger/audit tables are append-only or frozen once issued; references from history rows use `PROTECT`; document numbers come from `core.NumberSequence`. SQLite; every constraint below is enforced by the database.

## core

### NumberSequence
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| key | CharField |  |
| year | PositiveIntegerField |  |
| last_value | PositiveIntegerField |  |

Constraints: `uq_numseq_key_year`

### BusinessProfile
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| business_name | CharField |  |
| tagline | CharField |  |
| logo | FileField |  |
| address | TextField |  |
| city | CharField |  |
| state | CharField |  |
| pincode | CharField |  |
| contact_number | CharField |  |
| business_email | CharField |  |
| gstin | CharField |  |
| working_hours | CharField |  |
| map_embed_url | CharField |  |
| service_coverage | TextField |  |
| currency | CharField |  |
| currency_symbol | CharField |  |
| date_format | CharField |  |
| invoice_prefix | CharField |  |
| default_tax_rate | DecimalField |  |
| email_enabled | BooleanField |  |
| smtp_host | CharField |  |
| smtp_port | PositiveIntegerField |  |
| smtp_username | CharField |  |
| smtp_password_enc | TextField |  |
| smtp_use_tls | BooleanField |  |
| from_email | CharField |  |
| maintenance_reminder_days | CharField |  |
| warranty_reminder_days | CharField |  |
| upload_max_mb | PositiveIntegerField |  |

### ContactEnquiry
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField |  |
| email | CharField |  |
| mobile | CharField |  |
| subject | CharField |  |
| message | TextField |  |
| is_handled | BooleanField |  |
| created_at | DateTimeField |  |
## accounts

### Role
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| code | CharField | unique |
| name | CharField |  |

### User
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| password | CharField |  |
| last_login | DateTimeField | nullable |
| is_superuser | BooleanField |  |
| username | CharField | unique |
| first_name | CharField |  |
| last_name | CharField |  |
| is_staff | BooleanField |  |
| is_active | BooleanField |  |
| date_joined | DateTimeField |  |
| email | CharField | unique |
| mobile | CharField | unique, nullable |
| role | ForeignKey → Role | PROTECT |
| failed_login_count | PositiveSmallIntegerField |  |
| locked_until | DateTimeField | nullable |
| groups | ManyToManyField → Group |  |
| user_permissions | ManyToManyField → Permission |  |

### UserProfile
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| user | OneToOneField → User | unique, CASCADE |
| full_name | CharField |  |
| employee_code | CharField | unique, nullable |
| address | TextField |  |
| city | CharField |  |
| state | CharField |  |
| pincode | CharField |  |
| created_at | DateTimeField |  |

### PasswordResetOTP
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| user | ForeignKey → User | CASCADE |
| otp_hash | CharField |  |
| created_at | DateTimeField |  |
| expires_at | DateTimeField |  |
| attempts | PositiveSmallIntegerField |  |
| is_used | BooleanField |  |

Indexes: ['user', '-created_at']
## audit

### AuditLog
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| user | ForeignKey → User | SET_NULL, nullable |
| username | CharField |  |
| role | CharField |  |
| module | CharField |  |
| action | CharField |  |
| record_ref | CharField |  |
| previous_values | JSONField | nullable |
| updated_values | JSONField | nullable |
| timestamp | DateTimeField |  |
| ip_address | GenericIPAddressField | nullable |
| remarks | CharField |  |
## notifications

### Notification
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| user | ForeignKey → User | CASCADE |
| title | CharField |  |
| message | TextField |  |
| notif_type | CharField |  |
| related_module | CharField |  |
| related_id | PositiveIntegerField | nullable |
| related_ref | CharField |  |
| is_read | BooleanField |  |
| delivery_status | CharField |  |
| dedupe_key | CharField | nullable |
| created_at | DateTimeField |  |

Constraints: `uq_notif_user_dedupe`

### EmailDeliveryLog
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| notification | ForeignKey → Notification | SET_NULL, nullable |
| to_email | CharField |  |
| subject | CharField |  |
| body | TextField |  |
| is_retryable | BooleanField |  |
| status | CharField | choices |
| attempts | PositiveSmallIntegerField |  |
| last_error | CharField |  |
| next_retry_at | DateTimeField | nullable |
| created_at | DateTimeField |  |
| sent_at | DateTimeField | nullable |

### EmailTemplate
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| key | CharField | unique |
| subject | CharField |  |
| body | TextField |  |
| updated_at | DateTimeField |  |
| updated_by | ForeignKey → User | SET_NULL, nullable |
## masters

### ROBrand
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField | unique |
| description | TextField |  |
| logo | FileField |  |
| contact_info | CharField |  |
| is_active | BooleanField |  |
| created_at | DateTimeField |  |

### ROModel
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| brand | ForeignKey → ROBrand | PROTECT |
| name | CharField |  |
| model_number | CharField | unique |
| ro_type | CharField | choices |
| purification_technology | CharField |  |
| tank_capacity | DecimalField | nullable |
| description | TextField |  |
| warranty_months | PositiveIntegerField |  |
| filter_interval_days | PositiveIntegerField |  |
| is_active | BooleanField |  |
| created_at | DateTimeField |  |

Constraints: `ck_romodel_warranty`

### ProductCategory
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField | unique |
| description | TextField |  |
| is_active | BooleanField |  |
| created_at | DateTimeField |  |

### Unit
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField | unique |
| description | CharField |  |
| is_active | BooleanField |  |

### Supplier
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField | unique |
| contact_person | CharField |  |
| mobile | CharField |  |
| email | CharField |  |
| address | TextField |  |
| gstin | CharField |  |
| notes | TextField |  |
| is_active | BooleanField |  |
| created_at | DateTimeField |  |

### Product
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField |  |
| code | CharField | unique |
| category | ForeignKey → ProductCategory | PROTECT |
| brand | ForeignKey → ROBrand | PROTECT, nullable |
| ro_model | ForeignKey → ROModel | PROTECT, nullable |
| product_type | CharField | choices |
| description | TextField |  |
| unit | ForeignKey → Unit | PROTECT |
| purchase_price | DecimalField |  |
| selling_price | DecimalField |  |
| tax_rate | DecimalField |  |
| opening_stock | DecimalField |  |
| min_stock_level | DecimalField |  |
| reorder_level | DecimalField |  |
| current_stock | DecimalField |  |
| supplier | ForeignKey → Supplier | PROTECT, nullable |
| image | FileField |  |
| is_active | BooleanField |  |
| created_at | DateTimeField |  |
| updated_at | DateTimeField |  |

Constraints: `ck_product_prices`, `ck_product_tax`, `ck_product_stock_nonneg`

Indexes: ['name'], ['product_type']

### ServiceMaster
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField | unique |
| code | CharField | unique |
| description | TextField |  |
| standard_charge | DecimalField |  |
| estimated_duration_minutes | PositiveIntegerField |  |
| applicable_ro_types | CharField |  |
| default_maintenance_interval_days | PositiveIntegerField | nullable |
| show_on_website | BooleanField |  |
| is_active | BooleanField |  |
| created_at | DateTimeField |  |

Constraints: `ck_service_charge`
## customers

### Customer
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| customer_id | CharField | unique |
| user | OneToOneField → User | unique, SET_NULL, nullable |
| name | CharField |  |
| mobile | CharField | unique |
| email | CharField | unique, nullable |
| alternate_contact | CharField |  |
| address | TextField |  |
| city | CharField |  |
| state | CharField |  |
| pincode | CharField |  |
| registration_date | DateField |  |
| status | CharField | choices |
| remarks | TextField |  |
| created_at | DateTimeField |  |
| updated_at | DateTimeField |  |
## inventory

### StockTransaction
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| txn_number | CharField | unique |
| product | ForeignKey → Product | PROTECT |
| txn_type | CharField | choices |
| reference_type | CharField |  |
| reference_number | CharField |  |
| reference_id | PositiveIntegerField | nullable |
| qty_in | DecimalField |  |
| qty_out | DecimalField |  |
| previous_balance | DecimalField |  |
| new_balance | DecimalField |  |
| txn_date | DateTimeField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| remarks | CharField |  |
| idempotency_key | CharField | unique, nullable |

Constraints: `ck_stock_one_direction`, `ck_stock_balance_nonneg`

### StockReservation
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| product | ForeignKey → Product | PROTECT |
| quantity | DecimalField |  |
| reference_type | CharField |  |
| reference_id | PositiveIntegerField |  |
| reference_number | CharField |  |
| status | CharField | choices |
| issue_txn | OneToOneField → StockTransaction | unique, PROTECT, nullable |
| created_at | DateTimeField |  |
| resolved_at | DateTimeField | nullable |

Constraints: `ck_reservation_qty_pos`

### Purchase
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| purchase_number | CharField | unique |
| supplier | ForeignKey → Supplier | PROTECT |
| purchase_date | DateField |  |
| supplier_invoice_number | CharField |  |
| status | CharField | choices |
| subtotal | DecimalField |  |
| discount_total | DecimalField |  |
| tax_total | DecimalField |  |
| grand_total | DecimalField |  |
| paid_amount | DecimalField |  |
| returned_amount | DecimalField |  |
| payment_status | CharField | choices |
| stock_posted | BooleanField |  |
| remarks | TextField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| confirmed_at | DateTimeField | nullable |
| created_at | DateTimeField |  |

Constraints: `ck_purchase_amounts`

### PurchaseItem
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| purchase | ForeignKey → Purchase | CASCADE |
| product | ForeignKey → Product | PROTECT |
| quantity | DecimalField |  |
| unit_price | DecimalField |  |
| discount | DecimalField |  |
| tax_rate | DecimalField |  |
| taxable_amount | DecimalField |  |
| tax_amount | DecimalField |  |
| line_total | DecimalField |  |

Constraints: `ck_pitem_values`, `uq_pitem_purchase_product`

### PurchaseReturn
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| return_number | CharField | unique |
| purchase | ForeignKey → Purchase | PROTECT |
| return_date | DateField |  |
| total_amount | DecimalField |  |
| remarks | CharField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

### PurchaseReturnItem
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| purchase_return | ForeignKey → PurchaseReturn | CASCADE |
| purchase_item | ForeignKey → PurchaseItem | PROTECT |
| quantity | DecimalField |  |
| amount | DecimalField |  |
| stock_txn | OneToOneField → StockTransaction | unique, PROTECT |

### SupplierPayment
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| payment_number | CharField | unique |
| purchase | ForeignKey → Purchase | PROTECT |
| payment_date | DateField |  |
| amount | DecimalField |  |
| method | CharField | choices |
| reference | CharField |  |
| remarks | CharField |  |
| request_token | CharField | unique, nullable |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

Constraints: `ck_spay_amount_pos`

### StockAdjustment
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| adjustment_number | CharField | unique |
| adj_type | CharField | choices |
| adj_date | DateField |  |
| reason | CharField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

### StockAdjustmentItem
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| adjustment | ForeignKey → StockAdjustment | CASCADE |
| product | ForeignKey → Product | PROTECT |
| direction | CharField | choices |
| quantity | DecimalField |  |
| stock_txn | OneToOneField → StockTransaction | unique, PROTECT |
## sales

### Sale
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| sale_number | CharField | unique |
| customer | ForeignKey → Customer | PROTECT |
| sale_date | DateField |  |
| status | CharField | choices |
| subtotal | DecimalField |  |
| discount_total | DecimalField |  |
| installation_charges | DecimalField |  |
| delivery_charges | DecimalField |  |
| charge_tax_rate | DecimalField |  |
| tax_total | DecimalField |  |
| grand_total | DecimalField |  |
| include_installation | BooleanField |  |
| installation_address | TextField |  |
| payment_method | CharField |  |
| remarks | TextField |  |
| invoice | ForeignKey → Invoice | PROTECT, nullable |
| created_by | ForeignKey → User | SET_NULL, nullable |
| confirmed_at | DateTimeField | nullable |
| created_at | DateTimeField |  |

Constraints: `ck_sale_total`

### SaleItem
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| sale | ForeignKey → Sale | CASCADE |
| product | ForeignKey → Product | PROTECT |
| quantity | DecimalField |  |
| unit_price | DecimalField |  |
| discount | DecimalField |  |
| tax_rate | DecimalField |  |
| taxable_amount | DecimalField |  |
| tax_amount | DecimalField |  |
| line_total | DecimalField |  |
| serial_numbers | TextField |  |

Constraints: `ck_saleitem_values`, `uq_saleitem_sale_product`
## machines

### ROUnit
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| unit_id | CharField | unique |
| customer | ForeignKey → Customer | PROTECT |
| ro_model | ForeignKey → ROModel | PROTECT |
| product | ForeignKey → Product | PROTECT, nullable |
| serial_number | CharField | unique |
| purchase_date | DateField | nullable |
| purchase_invoice | ForeignKey → Invoice | PROTECT, nullable |
| purchase_invoice_ref | CharField |  |
| installation_date | DateField | nullable |
| installation_address | TextField |  |
| installation_technician | ForeignKey → User | SET_NULL, nullable |
| status | CharField | choices |
| verification_status | CharField | choices |
| source | CharField | choices |
| machine_notes | TextField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

### Warranty
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| warranty_number | CharField | unique |
| customer | ForeignKey → Customer | PROTECT |
| ro_unit | ForeignKey → ROUnit | PROTECT |
| product | ForeignKey → Product | PROTECT, nullable |
| serial_number | CharField |  |
| warranty_type | CharField | choices |
| duration_months | PositiveIntegerField |  |
| start_date | DateField | nullable |
| end_date | DateField | nullable |
| terms | TextField |  |
| is_voided | BooleanField |  |
| void_reason | CharField |  |
| created_at | DateTimeField |  |

### UnitHistory
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| ro_unit | ForeignKey → ROUnit | CASCADE |
| event | CharField | choices |
| from_value | CharField |  |
| to_value | CharField |  |
| note | CharField |  |
| changed_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |
## service

### ServiceRequest
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| request_number | CharField | unique |
| customer | ForeignKey → Customer | PROTECT |
| ro_unit | ForeignKey → ROUnit | PROTECT |
| request_type | CharField | choices |
| problem_category | CharField | choices |
| problem_description | TextField |  |
| priority | CharField | choices |
| preferred_date | DateField | nullable |
| service_address | TextField |  |
| status | CharField | choices |
| coverage | CharField | choices |
| coverage_note | CharField |  |
| coverage_decided_by | ForeignKey → User | SET_NULL, nullable |
| source | CharField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| request_date | DateTimeField |  |

### RequestStatusHistory
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| service_request | ForeignKey → ServiceRequest | CASCADE |
| from_status | CharField |  |
| to_status | CharField |  |
| changed_by | ForeignKey → User | SET_NULL, nullable |
| note | CharField |  |
| created_at | DateTimeField |  |

### ServiceJob
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| job_number | CharField | unique |
| job_type | CharField | choices |
| service_request | ForeignKey → ServiceRequest | PROTECT, nullable |
| customer | ForeignKey → Customer | PROTECT |
| ro_unit | ForeignKey → ROUnit | PROTECT |
| technician | ForeignKey → User | PROTECT |
| scheduled_date | DateField |  |
| scheduled_time | TimeField | nullable |
| service_address | TextField |  |
| priority | CharField | choices |
| description | TextField |  |
| status | CharField | choices |
| coverage | CharField | choices |
| reschedule_count | PositiveSmallIntegerField |  |
| inspection_notes | TextField |  |
| diagnosis | TextField |  |
| work_performed | TextField |  |
| service_notes | TextField |  |
| completion_remarks | TextField |  |
| confirmation_mode | CharField |  |
| confirmation_name | CharField |  |
| confirmation_note | CharField |  |
| confirmed_at | DateTimeField | nullable |
| review_note | CharField |  |
| started_at | DateTimeField | nullable |
| submitted_at | DateTimeField | nullable |
| completed_at | DateTimeField | nullable |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

Indexes: ['technician', 'status']

### JobAssignment
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| job | ForeignKey → ServiceJob | CASCADE |
| technician | ForeignKey → User | PROTECT |
| assigned_by | ForeignKey → User | SET_NULL, nullable |
| assigned_at | DateTimeField |  |
| ended_at | DateTimeField | nullable |
| reason | CharField |  |

### JobStatusHistory
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| job | ForeignKey → ServiceJob | CASCADE |
| from_status | CharField |  |
| to_status | CharField |  |
| changed_by | ForeignKey → User | SET_NULL, nullable |
| note | CharField |  |
| created_at | DateTimeField |  |

### JobServiceItem
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| job | ForeignKey → ServiceJob | CASCADE |
| service | ForeignKey → ServiceMaster | PROTECT |
| standard_charge | DecimalField |  |

Constraints: `uq_jobservice_job_service`

### JobSparePart
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| job | ForeignKey → ServiceJob | CASCADE |
| product | ForeignKey → Product | PROTECT |
| quantity | DecimalField |  |
| replaced_component | CharField |  |
| status | CharField | choices |
| reservation | OneToOneField → StockReservation | unique, SET_NULL, nullable |
| stock_txn | OneToOneField → StockTransaction | unique, PROTECT, nullable |
| created_at | DateTimeField |  |

Constraints: `uq_jobpart_job_product`, `ck_jobpart_qty_pos`

### ServiceImage
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| service_request | ForeignKey → ServiceRequest | CASCADE, nullable |
| job | ForeignKey → ServiceJob | CASCADE, nullable |
| kind | CharField | choices |
| file | FileField |  |
| caption | CharField |  |
| uploaded_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

Constraints: `ck_image_parent`

### ServiceCompletionReport
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| report_number | CharField | unique |
| job | OneToOneField → ServiceJob | unique, PROTECT |
| data | JSONField |  |
| generated_by | ForeignKey → User | SET_NULL, nullable |
| generated_at | DateTimeField |  |
## maintenance

### ComponentType
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| name | CharField | unique |
| product | ForeignKey → Product | PROTECT, nullable |
| standard_interval_days | PositiveIntegerField |  |
| recommended_usage_days | PositiveIntegerField | nullable |
| warranty_months | PositiveIntegerField |  |
| description | CharField |  |
| is_active | BooleanField |  |
| created_at | DateTimeField |  |
| applicable_models | ManyToManyField → ROModel |  |

Constraints: `ck_comptype_interval`

### ModelComponentInterval
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| ro_model | ForeignKey → ROModel | CASCADE |
| component_type | ForeignKey → ComponentType | CASCADE |
| interval_days | PositiveIntegerField |  |

Constraints: `uq_model_component_interval`, `ck_modelinterval_pos`

### ROUnitComponent
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| ro_unit | ForeignKey → ROUnit | PROTECT |
| component_type | ForeignKey → ComponentType | PROTECT |
| installed_product | ForeignKey → Product | PROTECT, nullable |
| installation_date | DateField |  |
| last_replacement_date | DateField |  |
| interval_days | PositiveIntegerField |  |
| interval_override_days | PositiveIntegerField | nullable |
| next_replacement_date | DateField |  |
| last_technician | ForeignKey → User | SET_NULL, nullable |
| warranty_end_date | DateField | nullable |
| status | CharField | choices |

Constraints: `uq_unit_component`

### ComponentReplacementHistory
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| ro_unit | ForeignKey → ROUnit | PROTECT |
| unit_component | ForeignKey → ROUnitComponent | PROTECT |
| component_type | ForeignKey → ComponentType | PROTECT |
| replacement_date | DateField |  |
| previous_replacement_date | DateField | nullable |
| product | ForeignKey → Product | PROTECT, nullable |
| quantity | DecimalField |  |
| technician | ForeignKey → User | SET_NULL, nullable |
| service_job | ForeignKey → ServiceJob | PROTECT, nullable |
| stock_txn | ForeignKey → StockTransaction | PROTECT, nullable |
| next_replacement_date | DateField |  |
| notes | CharField |  |
| created_at | DateTimeField |  |

### MaintenanceSchedule
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| maintenance_number | CharField | unique |
| ro_unit | ForeignKey → ROUnit | PROTECT |
| unit_component | ForeignKey → ROUnitComponent | PROTECT |
| component_type | ForeignKey → ComponentType | PROTECT |
| due_date | DateField |  |
| status | CharField | choices |
| source | CharField | choices |
| completed_job | ForeignKey → ServiceJob | SET_NULL, nullable |
| completed_at | DateTimeField | nullable |
| note | CharField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

Constraints: `uq_one_open_schedule_per_component`

### MaintenanceReminder
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| schedule | ForeignKey → MaintenanceSchedule | CASCADE |
| stage | CharField |  |
| notified | BooleanField |  |
| created_at | DateTimeField |  |

Constraints: `uq_maint_reminder_stage`

### WarrantyReminder
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| warranty | ForeignKey → Warranty | CASCADE |
| stage | PositiveSmallIntegerField |  |
| notified | BooleanField |  |
| created_at | DateTimeField |  |

Constraints: `uq_warranty_reminder_stage`
## billing

### Invoice
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| invoice_number | CharField | unique |
| invoice_type | CharField | choices |
| customer | ForeignKey → Customer | PROTECT |
| invoice_date | DateField |  |
| due_date | DateField | nullable |
| subtotal | DecimalField |  |
| discount_total | DecimalField |  |
| other_charges | DecimalField |  |
| tax_total | DecimalField |  |
| grand_total | DecimalField |  |
| paid_amount | DecimalField |  |
| adjustment_amount | DecimalField |  |
| status | CharField | choices |
| notes | TextField |  |
| service_job | ForeignKey → ServiceJob | PROTECT, nullable |
| ro_unit | ForeignKey → ROUnit | PROTECT, nullable |
| created_by | ForeignKey → User | SET_NULL, nullable |
| issued_at | DateTimeField | nullable |
| created_at | DateTimeField |  |

Constraints: `ck_invoice_amounts`, `uq_one_live_invoice_per_job`

### InvoiceItem
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| invoice | ForeignKey → Invoice | PROTECT |
| item_type | CharField | choices |
| description | CharField |  |
| product | ForeignKey → Product | PROTECT, nullable |
| serial_number | CharField |  |
| quantity | DecimalField |  |
| unit_price | DecimalField |  |
| discount | DecimalField |  |
| tax_rate | DecimalField |  |
| taxable_amount | DecimalField |  |
| tax_amount | DecimalField |  |
| line_total | DecimalField |  |

### Payment
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| payment_number | CharField | unique |
| invoice | ForeignKey → Invoice | PROTECT |
| customer | ForeignKey → Customer | PROTECT |
| payment_date | DateField |  |
| method | CharField | choices |
| amount | DecimalField |  |
| status | CharField | choices |
| transaction_reference | CharField |  |
| gateway_response | TextField |  |
| remarks | CharField |  |
| receipt_number | CharField | unique, nullable |
| request_token | CharField | unique, nullable |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

Constraints: `ck_payment_amount_pos`

### PaymentTransaction
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| payment | ForeignKey → Payment | PROTECT |
| reference | CharField | unique |
| gateway | CharField |  |
| status | CharField | choices |
| amount | DecimalField |  |
| response | JSONField |  |
| created_at | DateTimeField |  |

### CreditNote
| Field | Type | Notes |
|---|---|---|
| id | BigAutoField | PK |
| credit_note_number | CharField | unique |
| invoice | ForeignKey → Invoice | PROTECT |
| amount | DecimalField |  |
| reason | CharField |  |
| created_by | ForeignKey → User | SET_NULL, nullable |
| created_at | DateTimeField |  |

Constraints: `ck_creditnote_amount_pos`

## Status workflows
- **Service request:** new → under review → approved → assigned → in progress ⇄ waiting (customer / spare parts) → completed; cancelled / rejected from early states.
- **Service job:** assigned → accepted → in progress ⇄ on hold / waiting → submitted for review → completed | rejected for rework → in progress; cancelled.
- **Invoice:** draft → issued → partially paid → paid; overdue (derived); cancelled (service invoices, unpaid only). Corrections by credit note.
- **Purchase:** draft → confirmed (stock posted once) | cancelled (draft only). **Sale:** draft → confirmed | cancelled (draft only).
- **Payment:** success | failed | pending → resolved by the owner (success / failed).
- **Stock:** consumption is *reserved* when the technician submits a job and *issued* exactly once when the owner approves.

