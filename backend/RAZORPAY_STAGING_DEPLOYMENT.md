# Razorpay secure staging on Render

This is **test mode only**, with DEBUG=False. Existing production `config.settings`, local PostgreSQL settings, and `render.yaml` retain their previous behavior. Do not switch your existing production service or attach real customer data. The existing local refund #1 is not migrated or recovered by this deployment.

## Provisioning

1. After isolated local regression tests pass, commit the patch series and push the feature branch. Create a separate staging web service from that branch, with root directory `backend`. Disable auto-deploy until ready. Provision a fresh staging PostgreSQL database, a separate private Redis cache and a dedicated private non-evicting quota Redis instance (distinct server, not just logical database). Verify data isolation manually; comparing URL strings cannot establish actual data ownership. Use synthetic data only. Keep webhook/API test credentials confined to staging; preferably separate Razorpay test account from other environments, otherwise verify account and event ownership. Do not copy local transaction records or production secrets.
2. Create a separate Render Environment Group shared only by staging API and staging worker. Set the following values (all placeholders must be replaced, do not commit them):

| Variable | Value |
| --- | --- |
| DJANGO_SETTINGS_MODULE | config.razorpay_staging_settings |
| DEBUG | False |
| RAZORPAY_STAGING_ENABLED | true |
| STAGING_API_HOST | actual new staging web hostname, without https or path |
| STAGING_DATABASE_URL | fresh staging PostgreSQL internal connection string, TLS supported |
| STAGING_CACHE_REDIS_URL | private staging cache connection string |
| STAGING_QUOTA_REDIS_URL | distinct private quota Redis with noeviction |
| DJANGO_SECRET_KEY | fresh random secret at least 50 characters |
| JWT_SIGNING_KEY | different fresh random key at least 32 characters |
| MFA_ENCRYPTION_KEY | fresh Fernet key (keep stable across restarts) |
| STOREFRONT_ORGANIZATION_ID | ID of a dedicated synthetic organization after provisioning |
| RAZORPAY_KEY_ID | rzp_test_... |
| RAZORPAY_KEY_SECRET | matching test secret |
| RAZORPAY_WEBHOOK_SECRET | separate random secret, at least 32 characters |
| STAGING_FRONTEND_ORIGIN | optional separate staging HTTPS frontend URL |

Render supplies RENDER, RENDER_SERVICE_TYPE and RENDER_EXTERNAL_HOSTNAME. Never override these to bypass checks. Generate independent random secrets with `python -c "import secrets; print(secrets.token_hex(32))"` (run separately for each key); generate Fernet with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Never post generated values to chat or logs. No live credentials. Do not reuse a production MFA key.

3. Web service build command: `bash build.sh`. Start command: `bash start_razorpay_staging_web.sh`. Health check path `/health/`. The startup preflight verifies connectivity and quota/security policy and fails closed on missing requirements. Migration runs before Gunicorn. Verify actual HTTPS routing through Render; do not disable SSL redirect to hide proxy problems.
4. Deploy the web service first. In a separate paid Render Background Worker (root `backend`, same branch and staging environment group) use build command `pip install -r requirements.txt` and start command `bash start_razorpay_staging_worker.sh`. The worker verifies preflight and migration readiness before polling. Do not run migrations concurrently from the worker. Do not embed a reconciliation thread in Gunicorn. A worker has no webhook URL. Free web instances may sleep and cannot provide reliable continuous processing; background workers are paid. For a budget-limited smoke test, defer worker provisioning and do not expect queued events/refunds to finish. No service or paid plan is created by this patch.
5. Verify `curl -i https://ACTUAL-STAGING-HOST/health/` returns 200. Verify `curl -i -X POST -H 'Content-Type: application/json' --data '{}' https://ACTUAL-STAGING-HOST/api/payments/razorpay/webhook/` returns 403 (missing signature), not 200 or 503. This intentionally unsigned request proves route and rejection only, not real event delivery.
6. In Razorpay Test Mode create webhook using the actual staging URL `/api/payments/razorpay/webhook/` and matching webhook secret. Select exactly payment.captured, order.paid, refund.created, refund.processed, refund.failed. Verify successful signed delivery and subsequent reconciliation against an actual synthetic staging transaction. Do not use the old production hostname. Real test-mode gateway keys and webhook delivery must be checked independently.

## Boundaries

All secure checkout, fulfillment, shipment, return, disposition and refund policies are enabled only in the dedicated staging settings. Staff MFA and action step-up are mandatory; root/platform web admin and break-glass remain disabled. Existing recovery command is still local-only. The staging email backend discards mail rather than sending it or logging OTPs; customer/staff invitation and email-verification onboarding require a separate controlled fixture/provisioning workflow, not included here. A fresh database has no synthetic users, catalog or orders: a signed endpoint smoke test is possible, but full checkout/refund testing requires provisioning those records and configuring the correct organization ID. No existing local data is automatically transferred. Never disable MFA, quotas or approvals to seed test data. The worker and API must use the same isolated DB and gateway account. Quota persistence and network isolation require provider verification. This is not production readiness certification or live-mode support.

## Local regression

`python manage.py test crm.test_razorpay_staging crm.test_razorpay_checkout crm.test_razorpay_gateway_diagnostics crm.test_razorpay_reconciliation crm.test_return_approvals crm.test_order_fulfillment_approvals --settings=config.local_postgres_settings -v 1`

`python manage.py makemigrations --check --dry-run --settings=config.local_postgres_settings`

No model changes. Staging configuration changes do not migrate the existing local refund. For rollback, disable webhook in Razorpay, stop staging worker and web service, preserve staging DB for investigation; no production changes required.
