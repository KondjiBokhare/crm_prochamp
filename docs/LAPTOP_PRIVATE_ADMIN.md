# Laptop private administration — staged deployment

This is a candidate deployment, not a verified production service. Render stays unchanged. Root and break-glass web access are disabled in ordinary mode; platform access is disabled until explicitly enabled. A separate interactive root maintenance launcher is described below. The laptop OS and every local process are trusted: a malicious local process can forge loopback headers. Do not use a shared or compromised machine. Tailscale Serve must overwrite identity and HTTPS headers; verify this with another authorized device and an unauthorized device before enabling platform access. Never enable Funnel. Restrict tailnet grants to authorized operators and TCP 443 on this machine. Keep Windows supported and patched, disk encrypted and screen locked.

## Preparation
From backend in the existing venv install `python -m pip install -r requirements-private-admin.txt`. Run `python -m unittest config.test_private_admin_boundary`.

In a dedicated terminal set explicit production environment values, using hidden input for secrets. Copy the actual production DATABASE_URL, DJANGO_SECRET_KEY, JWT_SIGNING_KEY, MFA_ENCRYPTION_KEY, AUDIT_INTEGRITY_KEY, REDIS_URL, ACTION_QUOTA_REDIS_URL, ACTION_QUOTA_REDIS_PROVIDER, email provider configuration, ORGANIZATION_INVITATION_URL, STAFF_INVITATION_URL, FRONTEND_BASE_URL and relevant production policy flags. Invitation URLs must target the public origin, not the private hostname. Never commit or paste secrets. Set DEBUG=False, ADMIN_GATEWAY_HOST to the machine DNS name without trailing dot, PRIVATE_ADMIN_ALLOWED_LOGINS to comma-separated exact Tailscale login emails, and ADMIN_GATEWAY_SECRET to a fresh 64-character lowercase hex secret. Keep PRIVATE_ADMIN_ENABLE_PLATFORM=false. Use the same production cache and quota stores; Render internal cache may not be reachable from Windows. If so stop: do not substitute local memory or the quota store. A shared reachable application cache migration requires separate review.

Run `python manage.py check --settings=config.private_admin_settings`, `python manage.py check_security_readiness --production --settings=config.private_admin_settings`, and `python manage.py collectstatic --noinput --settings=config.private_admin_settings`. No migrations or workers. Start `python start_private_admin.py` only after checks pass. Confirm listener 127.0.0.1:8765 only. Direct localhost requests without ingress headers must return 404. In a separate terminal, after reviewing tailnet grants, `tailscale serve --bg http://127.0.0.1:8765`. Verify actual hostname, HTTPS and identity header behavior; do not relax checks to make it work. Verify unauthorized devices and forged identity headers are denied, public origin remains closed, API routes denied, root disabled, and static assets work. Only after credential rotation, independent operator verification and these checks may PRIVATE_ADMIN_ENABLE_PLATFORM=true be set and the process restarted. Test password/MFA, quotas, session/CSRF, logout, audit and public invitation links. Stop with `tailscale serve reset` (only if this is the sole Serve configuration) and Ctrl+C in the server terminal. No automatic startup yet.


## Root maintenance and operator identity binding

Use the same exact email for each operator's Tailscale login and TechGear account. The private server checks the Tailscale identity at ingress by panel and again at Django login and on authenticated requests. Different-email mapping is not supported. Set `PRIVATE_ADMIN_PLATFORM_LOGIN` and `PRIVATE_ADMIN_SECURITY_LOGIN` to distinct authorized identities; both are required when enabling the normal platform panels. Set `PRIVATE_ADMIN_ROOT_LOGIN` to the separate root identity when maintenance is needed. All must be members of `PRIVATE_ADMIN_ALLOWED_LOGINS` as appropriate. Existing local development settings and public Render settings are unchanged.

Before root maintenance: verify that the root's old exposed MFA seed has been replaced by the approved recovery procedure, verify signing-key strength, test unauthorized access from another device, and confirm restrictive tailnet grants. Do not bypass MFA or manually delete authenticator records. Invite the root operator using their own Tailscale account; grant only TCP 443 to the laptop for the maintenance interval. Use a supported, trusted and patched host, not a borrowed machine. Do not broaden an existing grant or use Funnel. The root operator and platform/security operators should be independent people.

Stop the existing Waitress process with Ctrl+C, retaining the explicitly configured production environment in the same terminal. Example values below are placeholders, not credentials:

```bash
export PRIVATE_ADMIN_PLATFORM_LOGIN='platform@example.com'
export PRIVATE_ADMIN_SECURITY_LOGIN='security@example.com'
export PRIVATE_ADMIN_ROOT_LOGIN='root@example.com'
export PRIVATE_ADMIN_ALLOWED_LOGINS="$PRIVATE_ADMIN_PLATFORM_LOGIN,$PRIVATE_ADMIN_SECURITY_LOGIN,$PRIVATE_ADMIN_ROOT_LOGIN"
python start_private_admin.py --root-maintenance --minutes 10
```

In Windows Git Bash, if Python does not detect an interactive terminal, use `winpty python start_private_admin.py --root-maintenance --minutes 10`. Enter a nonsecret maintenance reason (10–250 characters) and type `OPEN ROOT`. The duration may be 1–10 minutes and begins at authorization, not at sign-in. No persistent flag activates root mode. The existing Tailscale Serve proxy remains unchanged. Open the private hostname followed by `/admin/` from the root identity's trusted device; sign in with the root password and fresh TOTP. Only the pre-existing status page and logout are available: no generic Django model editing, account changes or business operations.

Root mode has a separate cookie namespace and an activation-specific session marker. It blocks both platform panels and denies new requests after the wall-clock or monotonic deadline, even with a valid old session. An already admitted in-flight request is not cancelled; the listener itself remains running. A new window requires a new process and fresh sign-in. Local JSONL admission audit records (window open, authorized root requests and process stop) are appended to `~/.techgear-private-admin/root-maintenance.jsonl`. Protect that folder with OS permissions; logs are not central, tamper-evident or a complete record of authentication outcomes. An audit write failure at admission denies the request. Do not include credentials in reasons. Abnormal process termination may omit the stop event.

Verify the root identity is the only admitted operator, both platform routes and generic root model routes return 404, login without OTP fails, logout works, root access expires, and a prior root cookie cannot open a new window. When finished, stop the process with Ctrl+C, remove the temporary root grant, and restart ordinary mode:

```bash
export PRIVATE_ADMIN_ALLOWED_LOGINS="$PRIVATE_ADMIN_PLATFORM_LOGIN,$PRIVATE_ADMIN_SECURITY_LOGIN"
unset PRIVATE_ADMIN_ROOT_LOGIN
# Enable only after credential/network acceptance is complete.
export PRIVATE_ADMIN_ENABLE_PLATFORM=false
python start_private_admin.py
```

Set `PRIVATE_ADMIN_ENABLE_PLATFORM=true` only after the independently verified platform operator credentials and access tests pass. Keep public Render `ROOT_ADMIN_ENABLED=false`, `PLATFORM_ADMIN_ENABLED=false` and `ADMIN_GATEWAY_MODE=disabled`. A local process with access to the trusted Windows host can still forge ingress metadata; this deployment is not an isolation boundary against a compromised host. Full runtime and external-device validation are required before production activation.

## Approved-device mode (single-operator production demonstration)

Strict per-operator Tailscale/account email matching remains the default. To use one trusted device for multiple distinct TechGear accounts, explicitly opt into `PRIVATE_ADMIN_ACCESS_MODE=approved-devices`. This is a single-operator/demo arrangement, not independent maker/checker security. All allowlisted network identities can reach both platform login pages in ordinary mode; only the explicitly configured developer network identity can reach the root login page during a maintenance window; they still need the configured account's own password, role and MFA. Root remains status-only and expires as above. Use separate browser profiles for concurrent platform logins, since both panels share a Django session cookie.

Device authorization is enforced by the Tailscale network policy, not by Django reading a client IP header. Enable Tailscale Device approval and review all existing devices. Replace broad access rules to the server with exact source Tailscale IPs (IPv4 /32; do not grant broad user selectors). For a dedicated tailnet, the following illustrative policy allows one approved device to the server HTTPS port:

```json
{"grants":[{"src":["100.64.0.10"],"dst":["100.64.0.10"],"ip":["tcp:443"]}]}
```

Replace the addresses with actual approved client/server Tailscale IPs. Preserve unrelated required rules only if they do not allow other devices to the private server. No Funnel, subnet exposure or broad wildcard access. Remove the source device from grants when revoking access, and revoke its device registration; review IP changes/re-registration. Verify a second device signed into the same Tailscale account but not in the source IP grant cannot fetch the static test URL (not just a disabled admin route), and verify a different authorized device can connect if one is available. The server machine itself remains trusted: its local processes can forge loopback metadata. Do not rely on network grants to isolate processes running on the server itself.

In the dedicated production terminal, stop the server, retain existing secret configuration and set:

```bash
export PRIVATE_ADMIN_ACCESS_MODE=approved-devices
export PRIVATE_ADMIN_ALLOWED_LOGINS='operator@example.com'
export PRIVATE_ADMIN_PLATFORM_LOGIN='platform@example.com'
export PRIVATE_ADMIN_SECURITY_LOGIN='security@example.com'
export PRIVATE_ADMIN_ROOT_LOGIN='root@example.com'
export PRIVATE_ADMIN_DEVELOPER_LOGIN='operator@example.com'
export PRIVATE_ADMIN_ENABLE_PLATFORM=false
python start_private_admin.py
```

`PRIVATE_ADMIN_ALLOWED_LOGINS` contains the actual Tailscale login identities of approved clients (not every TechGear account email). The three role-specific settings now identify distinct explicit TechGear accounts in this mode; all three are required. Verify the private static URL returns 200 on the approved device, the public admin endpoints return 404, and denied clients cannot reach the private static URL. Confirm all exposed MFA secrets are securely replaced and the signing key reviewed before enabling any privileged login. Use separate trusted people and strict mode for real independent approvals.

After acceptance, stop and restart with `PRIVATE_ADMIN_ENABLE_PLATFORM=true` for ordinary platform operation. For root, stop the process and run `python start_private_admin.py --root-maintenance --minutes 10`, supply a nonsecret reason and authorize with `OPEN ROOT`. Platform routes are blocked during root mode. After root work, Ctrl+C and restart ordinary mode; retain the three account mappings, unlike strict mode's removal of the root login setting. Root requires the developer network identity, the explicit root account and MFA, in addition to the console-created window. Restrict the developer identity to the trusted developer device with exact source-device grants; never share that identity or grant its other devices. Other approved identities are denied throughout the root window. The code does not attest OS-level developer identity or protect against malicious processes on the server host. Root's existing short window and authentication controls still apply. To return to strict mode, stop the process, unset `PRIVATE_ADMIN_ACCESS_MODE`, restore distinct identity grants and the strict email allowlist and restart with platform disabled until verified. No database changes or public Render config changes.
