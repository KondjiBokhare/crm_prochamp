# Restricted Razorpay demo on the existing Render service

**Test mode only.** No live Razorpay keys, real payments or actual fulfillment. The existing academic organization can be used with explicit shared-organization opt-in. This deliberately shares stock, coupons, order history and analytics; it does not isolate those business records. New orders are marked server-side and only marked orders qualify for demo gateway processing. Do not use shared mode if real business activity exists. This is a temporary demonstration mode, not a production payment launch. The storefront currently serves one configured tenant; it cannot serve the original and demo tenants concurrently. Do not enable on an actively used real-customer storefront. Use the existing separate staging deployment instead in that case. A separate database/service provides a stronger isolation boundary than this shared-database tenant scope. Never use real customer/payment/shipping data in the demo.

## Verify before enabling

Baseline: uploaded archive `6c80cbabd66483b37d1f900a01efc2ef8d7f6788`. No migration or production data copy is introduced. Existing production settings stay off unless explicitly enabled. Existing Razorpay staging/local behavior remains available. Back up the production database and record current Render environment and start command before changing configuration. Validate all tenant boundaries in isolated PostgreSQL first.

From backend with isolated local test settings:

```bash
python -m unittest config.test_razorpay_demo_policy
python manage.py test crm.test_razorpay_demo crm.test_razorpay_staging crm.test_razorpay_checkout crm.test_razorpay_reconciliation crm.test_razorpay_gateway_diagnostics crm.test_order_fulfillment_approvals crm.test_return_approvals crm.test_checkout_allocation --settings=config.local_postgres_settings
python manage.py makemigrations --check --dry-run --settings=config.local_postgres_settings
```

Use the configured isolated Docker PostgreSQL and its separate test database. SQLite skips the critical row-lock tests. Never run test or seed commands against Neon production. Run the normal CI suite before deploying. Only pure policy and existing JS Razorpay checkout unit tests were executed in the patch build environment; Django/PostgreSQL regression and real gateway checks are pending.

## Use the existing academic organization (no new tenant)

For an academic-only deployment, keep the existing storefront organization, catalog, staff and customers. Confirm that no real orders or fulfillment are taking place; back up the database. For public academic demos, explicitly enable all-customer mode; every eligible authenticated customer in this organization may place test orders. Use synthetic data only. Public access increases stock-reservation and gateway-abuse risk; existing per-account limits remain, not a complete public abuse defense. Do not use real payment or delivery details. The new-order switch applies to COD as well as online checkout. The optional customer allowlist remains available for controlled demos. Existing orders are not rewritten or retroactively marked. Inventory reservations, approved returns, coupon consumption and reporting behave normally against the existing organization, so demo figures will appear alongside earlier project data.

Use the same existing organization ID for `RAZORPAY_PRIMARY_ORGANIZATION_ID`, `RAZORPAY_DEMO_ORGANIZATION_ID` and `STOREFRONT_ORGANIZATION_ID` (expected 1; verify). Set `RAZORPAY_DEMO_SHARED_ORGANIZATION=true` on both Render and the laptop worker. With the switch absent/false, the separate-tenant requirement and name check remain unchanged. The existing organization does not need a `Demo ` name prefix in shared mode. Keep new-order creation disabled until the preflight, customer access policy, webhook and worker have been verified. Skip the separate-organization provisioning section below. Do not flip the shared flag or IDs while transactions are unresolved.

## Provision a separate demo organization (alternative)

1. In the existing private Platform Admin panel create a separate organization named `Demo TechGear`. Invite a separate Organization Admin; invite synthetic staff and assign appropriate independent maker/reviewer/approver permissions to product, order, shipment, delivery, return and inventory workflows. Complete required MFA. Add demo-only catalog/stock using the existing approved product workflow. Do not clone the original tenant's customers, orders or catalog inventory records. Use synthetic products/address details.
2. Read the new organization ID via the platform panel (or read-only shell). Preserve the original storefront organization ID (currently expected to be 1, verify). Do not select the same ID for primary and demo. If actual data isolation cannot be verified, stop.
3. Deploy the patch with demo disabled initially, and verify the normal storefront/CRM. Then schedule a controlled demo period with no real customer traffic. Switch the storefront to the separate demo organization, keeping new order creation frozen initially. Use existing customer registration/verification for synthetic accounts in that storefront. Obtain their actual user IDs via the read-only command below. Do not reuse real customer accounts or bypass authentication.

## Render environment (backend only)

Keep the normal `config.settings` module. Never set DEBUG=True or use staging settings on the production DB. Never manually override Render's RENDER/service/hostname variables. Update actual Render start command if dashboard does not automatically synchronize the Blueprint:

```bash
python manage.py check_security_readiness --production && python manage.py migrate --noinput && python manage.py check_razorpay_demo --if-enabled && gunicorn config.wsgi:application --bind 0.0.0.0:$PORT
```

Set these together only after verifying the chosen academic organization (or provisioning a separate demo tenant), backing up data and arranging a controlled test period:

| Variable | Value |
|---|---|
| RAZORPAY_DEMO_ENABLED | true |
| RAZORPAY_PRIMARY_ORGANIZATION_ID | original storefront organization ID |
| RAZORPAY_DEMO_ORGANIZATION_ID | existing organization ID in shared mode; distinct Demo TechGear ID otherwise |
| RAZORPAY_DEMO_SHARED_ORGANIZATION | true for academic shared mode; false for separate tenant |
| STOREFRONT_ORGANIZATION_ID | same demo organization ID (existing ID in shared mode) |
| RAZORPAY_DEMO_ACCEPT_NEW_ORDERS | false initially |
| RAZORPAY_DEMO_ALL_CUSTOMERS | true for open academic shared mode; false for restricted mode |
| RAZORPAY_DEMO_CUSTOMER_IDS | omit or leave empty in all-customer mode; otherwise comma-separated synthetic user IDs |
| RAZORPAY_KEY_ID | existing matching `rzp_test_...` ID |
| RAZORPAY_KEY_SECRET | existing matching test API secret |
| RAZORPAY_WEBHOOK_SECRET | distinct secret at least 32 characters, matching the test webhook |
| DEBUG | False |
| STAFF_TOTP_REQUIRED | true |
| ACTION_STEP_UP_REQUIRED | true |
| PRODUCT_CREATE_APPROVAL_REQUIRED | true |
| COUPON_APPROVAL_REQUIRED | true |
| SECURE_CHECKOUT_ENABLED | true |
| ORDER_FULFILLMENT_APPROVAL_REQUIRED | true |
| SHIPMENT_APPROVAL_REQUIRED | true |
| DELIVERY_APPROVAL_REQUIRED | true |
| RETURN_APPROVAL_REQUIRED | true |

Keep all existing signing, MFA, audit, database and Redis credentials/configuration unchanged. Approval/quotas remain enforced; payment/refund/webhook flags are set only by the guarded demo configuration. Use dedicated Razorpay test account/key scope where possible; verify ownership of any reused test keys. No need to change frontend environment variables; redeploy updated frontend. Check HTTPS and health on actual origin. Do not add secrets to GitHub or frontend. No separate paid service is created by this patch.

After the frozen demo deployment, use an existing synthetic buyer account or register one through the normal verified workflow. In shared mode with `RAZORPAY_DEMO_ALL_CUSTOMERS=true`, remove `RAZORPAY_DEMO_CUSTOMER_IDS` (or leave it empty); skip the ID query and allowlist instructions below. Once webhook and worker are verified, set `RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=true`. All eligible authenticated customers in the configured organization can then place COD or online test orders without individual configuration. From the private-admin-configured terminal in `backend`, query IDs only (replace 2 with the actual demo ID, typically 1 in shared mode):

```bash
python manage.py shell --settings=config.private_admin_settings -c "from accounts.models import User; print(list(User.objects.filter(organization_id=2,role='CUSTOMER',is_active=True).values_list('id',flat=True)))"
```

Verify each account belongs to your synthetic test users before adding its ID; IDs are not authentication credentials. Set `RAZORPAY_DEMO_CUSTOMER_IDS` to those IDs and `RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=true`. Preflight rejects mismatched tenants, invalid users, weak/missing gateway configuration and missing required approval policies. In restricted mode only explicitly selected demo buyers can create new orders, including COD. In explicitly enabled all-customer shared mode, all eligible authenticated customers in that organization may order. New demo orders are server-marked; the refund and reconciliation paths filter to the demo tenant and marker. Unmarked old orders are not processed by demo reconciliation.

## Webhook and worker

Configure the Razorpay **Test Mode** webhook URL:
`https://crm-prochamp-api.onrender.com/api/payments/razorpay/webhook/`

Use the matching secret and events: `payment.captured`, `order.paid`, `refund.created`, `refund.processed`, `refund.failed`. Remove or disable obsolete duplicate webhooks for this demo after reviewing their use. Test unsigned rejection (expect HTTP 403 with mode enabled, 503 with it disabled):

```bash
curl -i -X POST -H 'Content-Type: application/json' --data '{}' https://crm-prochamp-api.onrender.com/api/payments/razorpay/webhook/
```

A signed webhook only records an event; it does not itself settle a transaction. Customer payment resume can reconcile a payment, but refunds need the worker. For a free Render plan, run a dedicated laptop worker during the demonstration. Use a new terminal in `backend`, activate the existing venv, load the existing private environment (production connection/audit keys) and export the following extra variables. The local process must use the same production DB, external cache and test gateway credentials as the demo web service, never local PostgreSQL. Verify the actual database target independently. Do not launch the worker with development `.env` alone.

```bash
set -a
source ~/.techgear-private/admin.env
set +a
export DEBUG=False
export RAZORPAY_DEMO_ENABLED=true RAZORPAY_DEMO_WORKER_ENABLED=true
export RAZORPAY_PRIMARY_ORGANIZATION_ID=1
export RAZORPAY_DEMO_ORGANIZATION_ID=2 STOREFRONT_ORGANIZATION_ID=2
export RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=false
# Worker does not need a buyer allowlist to settle previously authorized orders.
export RAZORPAY_DEMO_CUSTOMER_IDS=''
# In shared all-customer mode also export RAZORPAY_DEMO_ALL_CUSTOMERS=true.
export STAFF_TOTP_REQUIRED=true ACTION_STEP_UP_REQUIRED=true
export PRODUCT_CREATE_APPROVAL_REQUIRED=true COUPON_APPROVAL_REQUIRED=true
export SECURE_CHECKOUT_ENABLED=true ORDER_FULFILLMENT_APPROVAL_REQUIRED=true
export SHIPMENT_APPROVAL_REQUIRED=true DELIVERY_APPROVAL_REQUIRED=true RETURN_APPROVAL_REQUIRED=true
# Enter the SAME test credentials as Render without echoing secret values.
for key in RAZORPAY_KEY_ID RAZORPAY_KEY_SECRET RAZORPAY_WEBHOOK_SECRET; do
  read -rsp "$key: " value; echo; export "$key=$value"
done
unset key value
python manage.py check_razorpay_demo --settings=config.razorpay_demo_worker_settings
python manage.py reconcile_razorpay_payments --watch --interval 30 --settings=config.razorpay_demo_worker_settings
```

Replace example IDs. For shared mode, use `export RAZORPAY_DEMO_SHARED_ORGANIZATION=true RAZORPAY_PRIMARY_ORGANIZATION_ID=1 RAZORPAY_DEMO_ORGANIZATION_ID=1 STOREFRONT_ORGANIZATION_ID=1` instead of the distinct ID example, after verifying the actual ID. Stop with Ctrl+C. Close this terminal afterwards. This settings module has no web routes; never use it for Gunicorn or the private admin service. It suppresses worker emails; in-app records continue. Run only with known target database, matching keys, and approved demo scope. Keep the worker online while testing, or use the same command without `--watch` for a bounded pass. Free Render web services and a sleeping/offline laptop do not provide continuous reconciliation. Ambiguous gateway order/refund creation remains held or escalated for review, not blindly retried. The existing manual refund-retry command stays local-development-only; this patch does not implement a demo operator retry or automated ambiguous-create recovery. Do not delete records or force statuses to clear unresolved transactions.

## End-to-end acceptance

- Separate mode: primary organization records and stock remain unchanged. Shared academic mode: existing stock/coupon/reporting changes are expected; verify historical unmarked orders cannot be processed by demo gateway operations. In restricted mode, unlisted customers cannot check out. In all-customer mode, verify two newly registered eligible customers can check out without an ID list, while inactive, locked, non-customer and other-tenant identities are denied. Verify that the new-order freeze still blocks new checkout in both modes and another tenant cannot start/reconcile/refund demo payments.
- Test checkout shows no real money warning. Complete test payment, verify capture and amount; test interrupted payment using My Orders/reconciliation. Test failed payment, duplicate callback/webhook and replayed request. No order confirmation without verified captured payment.
- With independently authorized staff, test full cancellation refund and eligible returned-item partial refund; observe queued/pending then processed status only after verified gateway result. Existing one-refund-per-payment and return eligibility limitations remain. Never send real money or ship demo products.
- Check both customer and CRM UI, original payment source (test simulation), audit records, refund records, stock, and tenant analytics. Confirm worker is processing only scoped rows. Test feature-off rollback in isolated DB first.

## Close the demo / rollback

First set `RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=false` on Render to stop new demo orders while leaving reconciliation active. Do not change the demo org, key or worker scope with held/pending/refund/review states unresolved. Review all open gateway attempts, webhook events and refunds in demo scope and settle or escalate through authorized operations. Only after resolution and backup stop the worker, disable the demo webhook, set `RAZORPAY_DEMO_ENABLED=false`, restore `STOREFRONT_ORGANIZATION_ID` to its original value and redeploy. Keep existing demo data for audit. Do not delete or overwrite historical transactions. If unresolved cases remain, leave the demo recovery configuration intact and escalate rather than switching blindly. Original tenant resumes its normal COD storefront after restore; in shared mode the storefront ID never changes and test records/stock movements remain in the project history. Remove unused test secrets from Render if no longer required.
