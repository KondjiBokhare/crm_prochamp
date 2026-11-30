# TechGear secure CRM architecture — Phase 1A

Baseline: `c0c45ad`. Development branch: `feature/secure-crm-architecture`.

## Implemented in this patch (runtime verification pending)
- New `PLATFORM_ADMIN` role, non-superuser, no organization membership, no CRM JWT access.
- Separate opt-in Django platform site at `/platform-admin/`, organization list and create only.
- Existing Django `/admin/` restricted to root superusers with staff flag.
- Platform accounts excluded from CRM staff management and staff role choices.
- Customer email verification cannot activate privileged staff accounts.
- Local-only management command to create restricted platform account (run on the intended database only).
- Local SQLite settings, separate from production database, email provider and Redis.
- Automated tests for platform/root separation, organization create audit entry, forbidden modification, JWT and verification boundaries.

## Verification
- Python syntax compilation and patch whitespace/application check performed in build environment.
- Django integration tests not run in build environment (Django not installed). Run on local isolated settings before commit. SQLite tests do not certify PostgreSQL compatibility.

## Next steps (not implemented in this patch)
- 1B: single-use, expiring organization-admin invitations and secure account activation, transfer/suspension authorization.
- 1C: organization admin user-management only; move staff creation from legacy superuser API to organization admin, prohibit self-escalation, add FINANCE and department-scoped action permissions.
- 1D: verify tenant isolation, explicit storefront tenant selection, cross-tenant tests and PostgreSQL RLS evaluation.
- 2: centralized action quota management (default 25/hour; security-specific limits, atomic Redis operations, durable quota enforcement).
- 3: MFA/step-up, session revocation, root emergency-only access, private gateway and direct-origin protection; disable legacy root JWT/admin API access after migration.
- 4: universal sequential Maker/Reviewer/Approver engine; independent decisions, final rejection, resubmission, immutable history, atomic execution and notifications.
- 5–7: catalog/inventory, support/orders/returns, marketing approvals.
- 8–9: payment/refund/transaction management and financial reporting.
- 10: full regression, security, concurrency and deployment testing.

## Deployment blocker
Do not enable platform panel on public production yet. MFA, private network access, root API removal, organization admin invitation workflow and complete RBAC/tenant isolation are pending. The existing root API behavior and organization-admin CRM rights are intentionally unchanged in this isolated patch. Do not apply migrations to production until backup and integration testing.

## Organization admin onboarding update
- Previous platform separation: user-reported `check`, migration consistency, six targeted tests, local migrations, panel login and organization creation passed.
- New initial admin invitation service and restricted Django panel module; invite email contains one-time 24-hour code, database stores only its digest. Activation creates a new organization-scoped ADMIN with `userManagement` only; no Django staff or superuser flag. Existing account promotion and second initial admin are blocked. Email failure revokes the invitation.
- Local settings renamed to `config.local_settings`, with previous SQLite file preserved. Local email delivered into ignored `backend/local_mail/`; never commit or share the activation code. Real delivery and activation URL need production configuration later.
- New migration `0005_organization_admin_invitation` and invitation security tests prepared; runtime verification pending. No production deployment; mandatory MFA, permission hardening, quota controls, active invite revocation UI, recovery/replacement workflow and PostgreSQL concurrency checks remain pending.

## Organization administration permission boundary
- User reports initial organization-admin activation succeeded after changing the activation template referrer policy to `same-origin`. Invitation automated test results not yet supplied.
- Organization admins now fail closed for business CRM page permissions even when legacy page grants exist; notification employee endpoints exclude admins and root. Frontend page guard mirrors the organization-admin boundary. Staff cannot be assigned `userManagement` via the organization-admin update API; organization admins cannot edit another organization admin.
- New backend and frontend regression tests prepared, not yet Django-runtime verified. Legacy root staff provisioning remains temporarily available. Staff invitations, role/department changes, Finance, action permissions, administrative audit views, quotas and MFA remain pending. Do not deploy until full regression and PostgreSQL testing.

## Staff onboarding update
- User-reported verification: 14 platform/invitation tests, 4 organization admin permission tests and 5 frontend permission tests passed; frontend build passed (8.56s). These are targeted results, not the full regression suite.
- Staff invitation API and activation page added. Only organization admins with userManagement may invite ordinary staff in their own organization. Password and organization are not accepted as input; administrative roles and permissions are blocked. One-time 24-hour codes are hashed and delivery failures revoke the invite. Acceptance rechecks the issuer's authority and creates an ordinary active staff account with selected permissions. Legacy password-based staff POST API removed, including for root; legacy root listing and other emergency privileges remain.
- Frontend User Management updated to invite staff without a password or organization selector. Pending invitations are not yet shown in a management list; revocation UI and staff lifecycle/recovery remain pending. Local file email delivery only; production URL unset by default.
- Staff invite endpoint uses preliminary DRF scoped 25/hour throttling, not the final atomic quota engine. MFA, activation abuse controls, private gateway, Finance, action-level permissions, cross-tenant regression and PostgreSQL concurrency tests remain pending. Do not deploy to production yet.
- New staff invitation tests and migration prepared; runtime tests and frontend build must be run locally.

## Finance role and local dashboard fixes
- User-reported verification: staff invitation 8/8 tests; full accounts regression 49/49 (includes those 8); local migration 0006; invite HTTP 201, activation HTTP 302, staff login and support GET HTTP 200. Frontend build for staff onboarding not shown in the latest log.
- Add FINANCE as an ordinary staff role in account models, invitation role choices, role contract and React role mapping; no implicit permissions or new financial operation endpoints. Existing role is the department designation for now; scoped Maker/Reviewer/Approver grants and their enforcement are next.
- Frontend notification components no longer request restricted business notifications for organization administrators, platform admins or root users; backend authorization remains unchanged. Explicit local storefront selection via LOCAL_STOREFRONT_ORGANIZATION_ID resolves the empty-catalog organization configuration issue when set to a valid local organization ID. Local SQLite retained.
- New migration 0007 and targeted tests prepared. Django runtime testing, React production build and browser verification are pending. Production deploy remains blocked; authority assignment, all approval gates, MFA, strict Redis quotas, cross-tenant security and PostgreSQL-specific tests are not completed.

## Approval authority assignment
- User-reported Finance checks: 2/2 backend tests, 7/7 frontend tests, migration 0007 and frontend build (6.98s) passed; local organization ID 1 selected. Browser confirmation of wishlist/notification fixes not supplied yet.
- Add explicit module-to-stage grants on User (`approval_authorities`, migration 0008), default empty. Existing role acts as department; one stage per module per staff member, page access required, role eligibility checked. Existing active staff grants editable by organization admin in User Management after invitation activation; no implicit grant, no cross-organization or self-assignment. Removing page access revokes matching grants. Audit update included in transaction. React displays assignment count and module dropdowns.
- Backend helper checks live user organization, active/ordinary staff status, role, page, module and stage. This is NOT the approval workflow engine: existing business writes are unchanged. Finance-specific grants, action granularity, independent request-stage decisions, MFA, atomic quotas, private access, root privilege removal, tenant isolation and production readiness are pending. No production deployment. Django runtime tests and frontend build pending.

## Tenant isolation hardening
- User-reported authority verification: 6/6 tests, migration 0008, authority assignment API HTTP 200 and frontend build 8.71s passed. Dynamic Maker/Reviewer/Approver dashboards remain pending with the workflow engine.
- Public storefront tenant resolution now requires an explicit valid server-side STOREFRONT_ORGANIZATION_ID. All public tenant resolution and the customer sync command use the same helper. No automatic first-category fallback. Local development uses LOCAL_STOREFRONT_ORGANIZATION_ID=1 for the existing test tenant; production must explicitly configure the intended Neon organization ID before release. No multi-store hostname routing in this change.
- Block foreign-tenant authenticated customers from selected storefront cart/wishlist/coupon context, protect the authenticated wishlist identity namespace against guests, add related-product/category scoping for public catalog/cart/wishlist/coupon/recommendation reads, remove cross-tenant email fallback in customer audit routing. Correct obsolete profile model import in sync command. Existing same-tenant cart visitor-ID ownership weakness is not fixed here.
- Eight targeted regression tests cover fail-closed settings, server tenant selection and cache partition, mismatched category, staff cross-tenant object reads/writes and relationship validation, foreign customer commerce access, wishlist identity protection and legitimate local access. Runtime verification pending. Existing account/CRM regression and PostgreSQL tests still required. No migration or production deploy in this patch.
- Next: atomic Redis action quotas (25/hour default per user/action, combined limits, bulk counting, failure policy), then MFA and universal approval engine. Complete tenant audit, PostgreSQL RLS, per-host storefront routing, root access hardening, legacy cart ownership and private media access remain release blockers or follow-up items; do not claim comprehensive isolation from these tests alone.

## Staff action quota foundation
- User-reported verification: tenant tests 8/8; full accounts/CRM regression 97/97 (includes tenant tests); local backend startup passed. Initial phase 1 scope tested locally; release blockers above still apply.
- Add dedicated Redis-backed staff write-attempt quotas: rolling 60 minutes, combined 25 per authenticated staff identity, per-route/action limits (defaults 25; lower limits via server configuration). Atomic Lua reservation checks both budgets using Redis time, with unique event IDs and expiration. No local cache fallback; Redis unavailability returns HTTP 503, exhausted quota returns 429 + Retry-After. Invalid input and later object-permission failures may consume an attempt; no refund after a business failure. Read-only requests and staff notification read-state housekeeping excluded. Staff invitations' explicit throttle also includes the combined quota. Auth lifecycle, customer/guest, Django-admin form and background-job quotas are separate work and not implemented here. No current staff batch-create endpoint; weighted reservation primitive is available for future per-item bulk endpoints; communication campaign dispatch is counted as one action, not one per recipient. No organization-wide cap or admin quota editing UI yet.
- Read-only own staff quota endpoint `/api/auth/action-quota/` added. Quota database URL must use a dedicated persistent non-evicting Redis service; existing evictable Render cache is unsuitable. Local settings default to `redis://127.0.0.1:6380/0` with separate key prefix. Never use production Redis for tests. Test-only regression settings disable quota checks for existing unrelated tests; dedicated Redis-backed tests explicitly enable quotas and use unique keys. No production deploy.
- Eight new integration tests prepared: cap and unchanged DB, combined budgets, per-action budgets, concurrency, expiry, outage, customer visibility, staff invitation coverage. Python syntax and patch checks only in build environment; Django/Redis unavailable here. Runtime, Redis durability/concurrency, production Redis configuration and UI remain to verify. Next: quota configuration UI/policy, remaining write surfaces, then MFA and universal approval engine.

## Staff quota configuration and indicator
- User-reported dedicated Redis PONG/noeviction, system and migration checks, 8/8 Redis-backed quota tests and server startup passed.
- Add nullable per-user combined hourly quota override (migration 0009). Null inherits the platform ceiling (currently 25); organization admins may set 1–25 for ordinary staff in their own tenant using the existing permission editor. Existing server-side per-action limits continue to apply. No self-edit, cross-tenant edit or admin target edit; no new privileges granted. Existing quota history is retained when configuration changes; lowering a limit below usage blocks subsequent controlled writes until usage drops or limit is restored. Configuration changes are audited via existing tenant management audit records.
- CRM toolbar shows own quota from the authenticated API, polling every 15 seconds, on focus and on manual refresh. Quota enforcement remains server-side. Quota display may lag between polls and is not a permission grant.
- Runtime migration, new targeted tests and frontend build require local verification. Per-user action-specific UI, customer/platform quotas, all remaining write surfaces, bulk integrations and MFA for sensitive admin changes still pending. Do not deploy to production.

## JWT session binding and revocation
- User-reported quota verification: 11/11 targeted tests, migration 0009 and frontend build (8.68s) passed. Browser logs show quota polling and staff update HTTP 200, support ticket creation HTTP 201. Exact displayed usage not independently verified.
- Add server-side AuthSession (migration 0010) binding JWT access and rotating refresh pairs to one session. Access requests verify active session, user and expiry; maximum session lifetime 7 days from login. Logout locks and revokes the session and all its refresh records, including when a previously rotated signed refresh token is submitted. Old unbound tokens require re-login. Separate device sessions remain independent. No plaintext tokens stored.
- React logout now attempts server revocation while clearing local tokens; network failure means server revocation is unconfirmed. Guard refresh writes against account changes. Existing CRM test fixtures now issue persisted sessions rather than detached access tokens. New security tests prepared; runtime and browser checks pending. PostgreSQL concurrency verification, session-management dashboard, MFA enrollment/login/step-up, private admin gateway, refresh replay policy, token storage/XSS hardening and root access hardening remain pending. No production deployment.

## Staff authenticator login
- User-reported session verification: all 114 accounts/CRM regression tests passed (567.140s), migration 0010 applied, frontend build 19.45s, browser login/logout/re-login HTTP 200.
- Local staff/organization-admin JWT login now requires TOTP after password verification. First sign-in enrolls an authenticator via QR/manual key, subsequent sign-ins require current code. No JWT before successful code verification. Single active hashed challenge expires in five minutes; encrypted secret stored with separate Fernet key; account-level five failed attempts per 15-minute window; used TOTP counter rejected. Old unverified sessions cannot authenticate or refresh when policy requires MFA. Verified sessions retain MFA timestamp on refresh. React keeps challenge and setup secret only in component memory.
- Migration 0011 and eight targeted tests prepared. Install new Python dependencies before running system checks. Local policy enabled, regression fixture policy disabled except dedicated tests; production policy defaults off. This is initial local enrollment only: password-only first enrollment needs independent onboarding proof before production. Customer enrollment, recovery codes, device reset/rotation, Django Platform Admin MFA, action step-up, distributed password throttling, cleanup, audit events, PostgreSQL concurrency and private gateway remain pending. Do not deploy; do not share QR/setup key, challenge or codes. No production database connection.
