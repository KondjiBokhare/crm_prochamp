# Security audit and deployment readiness

Baseline: `9a66c44`. This is a source review and corrective patch, not a penetration-test certification.

## Release blockers and validation

| Control | Source finding | Required evidence |
| --- | --- | --- |
| Quota infrastructure | Dedicated Redis URL missing in Render definition; application cache is evictable | Provision private separate Redis with noeviction; verify persistence, restart behaviour and concurrent quota tests |
| Staff authentication | JWT session validation and revocation exist; staff MFA defaults off in base settings | Enable and verify MFA enrollment, recovery and step-up before release |
| Browser credentials | Access and refresh JWTs are stored in sessionStorage, accessible to injected JavaScript | Review CSP, XSS attack surface and cookie-based refresh redesign with CSRF protection; test logout and token rotation |
| Permissions and tenant scope | Existing independent approval, page grants and tenant checks | Run full suite and direct API/negative tests for every module; confirm concurrency tests actually run on PostgreSQL |
| Admin gateway | Root and platform panels disabled by default; private gateway supported | Verify private access and direct-origin denial if enabling any panel |
| Checkout and payment | Secure payment workflows are gated; production payment functionality not certified | Keep test payment and refund functionality isolated; reconcile gateway and database state before enabling |
| Deployment | HTTPS/cookie protections partly configured; no live verification | Run Django deploy checks, test actual origin, TLS/HSTS, CORS and CSRF; verify approval flags and security headers |

## Local verification

From backend, with isolated PostgreSQL and dedicated Redis running:

```sh
python manage.py check --settings=config.local_postgres_settings
python manage.py check_security_readiness --settings=config.local_postgres_settings
python manage.py test accounts.test_security_readiness crm.test_critical_action_limits accounts.test_action_quotas crm.test_approval_center --settings=config.local_postgres_settings -v 1
python manage.py test --settings=config.local_postgres_settings -v 1
```

Inspect full-suite failures individually; legacy fixtures may assume different optional policies. Do not disable production controls to get green tests. Confirm no skipped security/concurrency tests before release.

From frontend:

```sh
node --test
npm run lint
npm run build
```

## Production review

Configure `ACTION_QUOTA_REDIS_URL` manually with a private, separate Redis service. Different database numbers on the same instance are not isolation. Ensure non-eviction and provider-supported durability; the command does not prove restart durability. The existing Render application cache remains separate. No new paid service is provisioned by this patch. Do not expose connection strings in logs or commits.

```sh
python manage.py check --deploy
python manage.py check_security_readiness --production
```

The readiness command is read-only; it reports blockers rather than enabling policies. It is deliberately not installed in the automatic startup command, so an unreviewed config update cannot unexpectedly shut down the existing service. Treat failed checks as a release stop. Verify the actual deployed service and browser manually before any release approval.

## Naming compatibility

Existing local SQLite/media paths, local signing keys, persisted browser coupon key, original archive names in historical records, and Git history are not renamed. Changing these could orphan data, invalidate sessions or lose saved browser state. No new numbered milestone prefixes are used.
