# Razorpay Refund & Webhook Integration (isolated Test Mode)

Do not expose Django DEBUG or local development signing keys through a public tunnel. This patch retains the existing local-only payment/refund policies; Render production activation requires a separate hardened staging configuration and deployment review. The webhook path is `/api/payments/razorpay/webhook/`. Never register localhost or an unverified production URL with Razorpay.

## Environment

`config/settings.py` loads `backend/.env`. Existing exported variables take precedence. Keep `.env` untracked and use the original test merchant credentials. Never paste secrets into logs or chat. Add these entries alongside existing local database, Redis and approval configuration:

```dotenv
RAZORPAY_KEY_ID=rzp_test_REPLACE
RAZORPAY_KEY_SECRET=REPLACE
RAZORPAY_WEBHOOK_SECRET=REPLACE_WITH_INDEPENDENT_RANDOM_SECRET
LOCAL_PRODUCT_CREATE_APPROVAL_REQUIRED=true
LOCAL_COUPON_APPROVAL_REQUIRED=true
LOCAL_SECURE_CHECKOUT_ENABLED=true
LOCAL_ORDER_FULFILLMENT_APPROVAL_REQUIRED=true
LOCAL_SHIPMENT_APPROVAL_REQUIRED=true
LOCAL_DELIVERY_APPROVAL_REQUIRED=true
LOCAL_RETURN_APPROVAL_REQUIRED=true
LOCAL_REPLACEMENT_APPROVAL_REQUIRED=true
LOCAL_RAZORPAY_TEST_ENABLED=true
LOCAL_RAZORPAY_REFUND_ENABLED=true
LOCAL_RETURN_REFUND_APPROVAL_REQUIRED=true
LOCAL_RAZORPAY_WEBHOOK_ENABLED=true
```

Apply migration 0018 before starting API and workers. Generate secret with `python -c "import secrets; print(secrets.token_hex(32))"`. For a future deliberately hardened public **test** endpoint, register the same secret and only `payment.captured`, `order.paid`, `refund.created`, `refund.processed`, `refund.failed`. Signed events are stored as bounded metadata and processed through authenticated GETs, not trusted as proof of financial changes. No POST is issued by the webhook. Local signature/duplicate tests do not need a public endpoint.

## Existing stuck refund (local operator shell)

Stop reconciliation worker before explicit recovery; keep the same original test key. Default command shows local state only:

```bash
python manage.py recover_razorpay_refund --refund-id 1 --settings=config.local_postgres_settings
python manage.py recover_razorpay_refund --refund-id 1 --reconcile --settings=config.local_postgres_settings
```

`--reconcile` uses GETs only and applies matching processed evidence; no new refund. `REMOTE_NOT_FOUND_NO_RETRY` means the refund is still unresolved. Zero results are not proof that a previous POST never arrived. For an existing pre-migration `CREATING` claim, verify the original captured payment and zero refunds using the same merchant, confirm no concurrent/dashboard refund, verify the original receipt and the provider's same-payment receipt duplicate protection, and obtain operator confirmation before this optional command:

```bash
python manage.py recover_razorpay_refund --refund-id 1 --retry --allow-legacy-retry --settings=config.local_postgres_settings
```

For post-migration claims use `--retry` without the legacy flag. Retry checks exact original capture, empty refund list, applied independent approval evidence, same amount/receipt, current account, expired two-minute lease and maximum three operator recovery attempts. No state reset, no new refund row, no changed amount or receipt. New creations persist an idempotency key before the POST. Legacy recovery depends on Razorpay's documented same-payment receipt protection because the historical request lacked the header. Never retry legacy claims if that guarantee is not available for the account or if provider evidence is incomplete. A provider error does not imply a successful refund or permission to issue another one. REVIEW requires separate investigation, not a reset. No automatic POST retry. HTTP status and a small allowlist of error reasons are saved; old provider errors cannot be recovered. No raw payment bodies, API secrets or provider identifiers are printed by the recovery command. CLI access is privileged local shell access, not a CRM user action or MFA bypass exposed via HTTP.

Resume worker after inspection/recovery:

```bash
python manage.py reconcile_razorpay_payments --watch --interval 15 --settings=config.local_postgres_settings
```

References: https://razorpay.com/docs/webhooks/refunds/ and https://razorpay.com/docs/api/refunds/create-normal/ (normal refund idempotency and duplicate receipt behavior). Test mode does not transfer real funds. Full/partial refunds and one refund per original payment retain existing restrictions. No COD payout, live payment switch, or public recovery endpoint is added.
