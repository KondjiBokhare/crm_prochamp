# Existing Render + Neon deployment

Keep automatic deploy and Blueprint automatic sync disabled until validation. Do not import a new Blueprint or recreate services. Review the existing Blueprint association and sync preview; alternatively configure the existing services manually. Removing the obsolete Render Postgres declaration is not a database deletion request. Keep Neon production DATABASE_URL and existing signing/encryption keys unchanged. Do not copy local demo data or credentials.

## Prerequisites
- Keep the untouched Neon backup branch, create a separate temporary migration-test branch from production, and take a fresh backup before final deployment. Use only its direct SSL connection for migration rehearsal; never run CI against Neon production.
- Dedicated quota Redis must be a different instance from application Redis, noeviction, private/authenticated TLS for external service. Verify metadata access and persistence. Do not reuse the application cache or disable quotas. Existing Render free cache can remain. Readiness command must pass before migrations.
- Preserve existing MFA, JWT, Django and audit keys; provision missing ones securely only after checking existing data. Confirm tenant ID in Neon. Set DEBUG=False, STAFF_TOTP_REQUIRED=true, ACTION_STEP_UP_REQUIRED=true. Keep public root/platform admin disabled. Verify enrolled organization admin access before enabling staff MFA.
- Keep both browser-cookie flags false until same-site HTTPS or a same-origin proxy is validated; legacy bearer mode is a temporary compatibility decision, not equivalent protection.
- Render free SMTP is blocked: configure existing Apps Script relay via EMAIL_PROVIDER=apps_script, GOOGLE_APPS_SCRIPT_URL and GOOGLE_APPS_SCRIPT_SECRET. Confirm DEFAULT_FROM_EMAIL. Keep CUSTOMER_NOTIFICATION_EMAIL_ENABLED=false and worker stopped until queue review. Signup and staff authentication emails may still be sent; use owned addresses in testing. Worker requires separately managed execution; not launched by web startup.
- Payment test keys, webhooks, refunds and live payment stay disabled in base settings. Use dedicated Razorpay staging settings only. COD and approval flags below are opt-in after rehearsal.

## Feature flags (set true together after rehearsal and role/approval verification)
- `SECURE_CHECKOUT_ENABLED=true`
- `ORDER_FULFILLMENT_APPROVAL_REQUIRED=true`
- `SHIPMENT_APPROVAL_REQUIRED=true`
- `DELIVERY_APPROVAL_REQUIRED=true`
- `RETURN_APPROVAL_REQUIRED=true`
- `REPLACEMENT_APPROVAL_REQUIRED=true`
- `SUPPORT_APPROVAL_REQUIRED=true`
- `CAMPAIGN_APPROVAL_REQUIRED=true`
- `SEGMENT_APPROVAL_REQUIRED=true`
- `LEAD_APPROVAL_REQUIRED=true`
- `PROMOTION_APPROVAL_REQUIRED=true`
- `REVIEW_APPROVAL_REQUIRED=true`
- `CATEGORY_CREATE_APPROVAL_REQUIRED=true`
- `PRODUCT_CREATE_APPROVAL_REQUIRED=true`
- `COUPON_APPROVAL_REQUIRED=true`

## Rehearsal and deployment
Use a separate terminal with test branch DATABASE_URL, isolated Redis and safe email settings; confirm host/branch independently before commands. Set DJANGO_SETTINGS_MODULE=config.settings and required secrets securely. Run `python manage.py check`, `python manage.py makemigrations --check --dry-run`, `python manage.py showmigrations`, `python manage.py migrate --plan`, then `python manage.py migrate --noinput` only on the rehearsal branch. Do not run the test suite using production credentials. Run full CI with its ephemeral PostgreSQL/Redis; frontend node tests now included.

Existing backend startup: `python manage.py check_security_readiness --production && python manage.py migrate --noinput && gunicorn config.wsgi:application --bind 0.0.0.0:$PORT`. This deliberately blocks startup without security prerequisites. Free Render has no separate predeploy command; migrations must be reviewed beforehand. Stop if any migration is destructive or readiness fails. Do not reset databases. Deploy backend then frontend; check health, auth, MFA, approval workflows and COD on owned test accounts. Configure static headers in existing Render dashboard from render.yaml if not Blueprint managed. Report-only CSP first; inspect console and actual HTTP headers before enforcing. Enable auto-deploy after CI only after successful verification.

Rollback: stop further deployments, inspect logs, restore previous compatible application release only after checking migration compatibility. Database restore is a separate deliberate operation and can lose writes since snapshot; never automatically overwrite production. Preserve backup and logs.

## Managed security quota Redis (Upstash)

Standard Redis remains the default. Upstash is an explicit provider option for demo deployments; no missing metadata automatically selects it. Keep the dedicated Upstash database primary-only with eviction disabled, and never use it for the ordinary application cache. Use `ACTION_QUOTA_REDIS_PROVIDER=upstash` and an authenticated `rediss://default:<token>@<database>.upstash.io:6379` TCP URL in `ACTION_QUOTA_REDIS_URL`. No SSL-disabling URL options or database index other than zero. Preserve existing Render `REDIS_URL`. Do not expose tokens in terminal arguments, logs or Git.

Before changing Render, run the local probe with the local settings module:

```bash
read -rsp "Upstash Redis URL: " UPSTASH_TEST_URL; echo; export UPSTASH_TEST_URL
python manage.py check_security_readiness --upstash-test --settings=config.local_postgres_settings
unset UPSTASH_TEST_URL
```

The probe uses the actual quota Lua script with random, isolated keys. It checks weighted reservation, action and combined denial, inspect without reservation, TTL, expiration, and competing requests for the last action unit. When a Redis application cache is configured, verify the probe keys are not visible there. Only the generated probe keys are cleaned up; normal application counters are untouched. A failed probe blocks managed readiness. Local probe does not switch application runtime quota settings. Production startup repeats the probe before migrations. Network errors and free-tier exhaustion continue to fail closed in the existing runtime quota handlers.

Upstash documents always-on persistence (https://upstash.com/docs/redis/features/durability), but `run_id`, `loading` and `aof_enabled` can be unavailable. Managed readiness explicitly reports this observability limitation. The probe is not a restart durability or failover test; free tier lacks additional replication redundancy. Confirm provider ownership, no eviction, primary-only routing and operational limits before public release. Do not use this as a production security certification. Do not rotate to a new quota database while live writes are enabled; pause writes and wait out the longest active window (one hour) before a cutover to avoid resetting budgets.
