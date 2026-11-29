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
