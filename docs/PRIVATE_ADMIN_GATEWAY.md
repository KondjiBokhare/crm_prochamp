# Private administration gateway

## Local development only (current step)

Use `config.local_settings` and bind the development server to `127.0.0.1:8000`.
The local mode allows loopback peers and local Host names only. It is deliberately
not selectable via an environment variable in base settings. Root web access
still needs its existing explicit enable flag; platform panels still require
password, MFA and role/session checks. The CI test-only settings module retains
the configured CI database and admits loopback test clients.

Do not expose the development server through a tunnel or a reverse proxy.
A local proxy can make a remote connection appear to be a loopback connection.

## Production target (not provisioned by this patch)

```text
Public browser -> public application origin (admin gateway disabled)
Authorized operator -> private VPN / identity-aware gateway -> private origin
                      -> Django network admission guard -> password + MFA -> role checks
```

Keep `ADMIN_GATEWAY_MODE` unset (disabled) on the public origin, even if
`PLATFORM_ADMIN_ENABLED` is required for invitation/recovery workflows. All
three administrative prefixes return 404 on that origin, including login,
logout, quota and nested routes. Customer/storefront APIs and token-based
activation/recovery URLs are intentionally unaffected. Root web stays disabled.

A separately protected private origin is required for web administration. Set
its environment configuration only after actual network isolation is in place:

| Variable | Required value |
| --- | --- |
| `ADMIN_GATEWAY_MODE` | `private` |
| `ADMIN_GATEWAY_HOST` | Dedicated private DNS hostname (no scheme, port or path) |
| `ADMIN_GATEWAY_TRUSTED_PEERS` | Comma-separated exact IP addresses of the authenticated reverse proxy as observed by Django; not client IPs or CIDRs |
| `ADMIN_GATEWAY_SECRET` | Unique cryptographically random 32-byte token represented by 64 lowercase hexadecimal characters |
| `DJANGO_ALLOWED_HOSTS` | Include the exact private hostname |
| `PLATFORM_ADMIN_ENABLED` | `true` for the platform panels |
| `ROOT_ADMIN_ENABLED` | Keep unset/false except separately authorized maintenance |

The private gateway must authenticate the operator (VPN/identity-aware access),
remove any incoming `X-TechGear-Admin-Gateway` and replace it with the server-only
secret. It must enforce TLS and overwrite forwarded scheme/host/IP headers,
restrict its upstream routes to the control-plane prefixes, and preserve the
exact private Host. Never deliver the secret to a browser, use it as a URL
parameter, store it in the repo, or log request headers. Use a secret manager.
Configure Django's trusted HTTPS scheme handling only with a reverse proxy
that overwrites the forwarded scheme; alternatively use native TLS to Django.
Ensure the private origin is reachable **only** from the gateway via firewall or
private networking. Protect gateway-to-origin transport. Do not trust client
forwarding headers or a shared public ingress IP as an independent trust boundary.

Existing Render public web service is not a private origin. This patch does not
create a VPN, Cloudflare Access policy, DNS record, second service or firewall.
Do not enable private mode on that public service as a substitute for isolation.
Provider capabilities, proxy source addresses, session cookies/CSRF, shared
PostgreSQL and Redis, and gateway identity controls must be verified before deployment.
Existing platform login peer rate limit sees the network peer, which may be the
same gateway for all operators; the gateway should also enforce per-identity
rate limits. No untrusted X-Forwarded-For parsing is added here.

## Acceptance checks before production

- From outside the VPN/gateway, all three prefixes and direct-origin attempts
  fail (including copied session cookies, forged forwarding headers and wrong
  gateway credentials). Public storefront, activation and recovery remain usable.
- A real authenticated gateway request reaches login; missing/wrong app MFA,
  role, session or CSRF still fails. Logout and protected pages work only inside
  the gateway. Gate denial and protected responses have no-store cache headers.
- Confirm secret rotation at both ends, gateway audit/alerts, origin access logs
  without credentials, and the behavior during outages. Do not open a bypass.
- Exercise actual private DNS, VPN access, direct-origin rejection, proxy TLS,
  concurrent operations, and emergency console recovery before production.

This is defense in depth. A compromised trusted gateway, stolen gateway secret
combined with trusted peer access, or compromised host/database can defeat the
boundary. Gateway denial is evaluated on every protected request but does not
by itself revoke an application session. Existing account/session revocation
mechanisms remain in place.
