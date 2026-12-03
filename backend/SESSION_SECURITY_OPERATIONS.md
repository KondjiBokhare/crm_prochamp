# Session replay containment and staff sessions

Organization Admin → User Management → Sessions. Select a session or explicitly select all, provide a 10–300 character reason and a fresh authenticator code. The API never returns JWTs or refresh token identifiers. Only the ordinary staff of that organization are eligible; protected recovery accounts and other administrators are excluded. The admin needs userManagement permission. A successful revoke and audit append are atomic. If audit integrity is damaged, use the established emergency security procedure rather than bypassing audit checks.

An unexpired rotated refresh token replay revokes its whole session family. New staff access tokens expire in ten minutes (customer access tokens remain thirty minutes); the seven-day absolute session expiry remains unchanged. Existing access tokens are still checked against the server session on every authenticated request. The alert is best-effort and does not gate replay containment. A stolen current bearer pair may still work until detected or revoked. Revoke all affected sessions and use account recovery/reset if credentials were also compromised. No IP binding is used; legitimate networks can change.

Use only a single active tab per login during testing. Duplicated tabs may share a refresh token; losing a successful refresh response can also cause a replay on retry. This intentionally requires fresh sign-in. Browser token storage is still JavaScript-accessible; a cookie/CSRF migration and cross-tab coordination are a separate deployment-sensitive change. In-flight operations admitted before revocation may complete. This does not harden the separate platform Django admin session mechanism.

Tests:

```
python manage.py test accounts.test_session_security accounts.test_staff_session_management accounts.test_staff_department accounts.test_action_mfa crm.test_staff_security_alerts --settings=config.local_postgres_settings -v 1
```

No schema migration. Verify frontend tests, lint, production build, separate browser sessions, permission-change revocation, MFA and security alerts before production. Do not copy real tokens into chat or logs.
