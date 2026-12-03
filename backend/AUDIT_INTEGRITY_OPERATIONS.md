# Audit integrity operations

## Before migration 0020

- Complete migration 0019 first. Back up the database securely and verify restore access. Stop web/API and all background workers that can write audit records before starting migration 0020. Resume only on the new code after verification. On PostgreSQL the migration is transactional; do not attempt an old-code writer against the new schema.
- Use a stable signing secret. For production, configure a dedicated high-entropy `AUDIT_INTEGRITY_KEY` in the service secret store, shared by the migration, web process and workers, before the first migration. Never commit or print it. Without a dedicated key the implementation derives a domain-separated HMAC key from `SECRET_KEY`; changing that secret later invalidates verification. Local SQLite and PostgreSQL respectively use `LOCAL_AUDIT_INTEGRITY_KEY` and `LOCAL_POSTGRES_AUDIT_INTEGRITY_KEY`, or their isolated local development signing secrets. Do not copy production keys to local development. Do not rotate the selected key without a separately designed and tested historical-key rotation procedure.
- Run `python manage.py migrate --settings=config.local_postgres_settings` for local PostgreSQL. Migration seals each existing tenant's audit records in primary-key order, without rewriting their descriptions, timestamps or identities. It deliberately has no reverse migration for the baseline seal. A successful baseline establishes integrity **from that point forward**, not proof that the historical records were genuine before migration. A previously altered record will be sealed as it currently exists.

## Check and checkpoint

Organization Admin can manually verify their own complete chain in Audit Logs. The POST endpoint uses the existing staff-action quota where enabled, rejects all filters and tenant parameters and returns no secret or digest. Up to 10,000 records are checked; larger chains explicitly require the command below. Results describe a point in time. Successful/empty/limited checks create an audit READ entry afterwards; damaged-chain checks instead write a server warning without modifying the evidence. This is not a continuous alerting service.

For a full check, with the same settings and key as the application:

```bash
python manage.py verify_audit_integrity --organization-id 1 --settings=config.local_postgres_settings
```

Save the printed `organization`, `sequence`, and `digest` from a VERIFIED result in independently protected, off-database storage under a different trust boundary. Keep earlier checkpoints. This command does not write or automatically transmit them. To confirm that a later chain still contains a previously trusted checkpoint:

```bash
python manage.py verify_audit_integrity --organization-id 1 --expected-sequence 123 --expected-digest YOUR_PREVIOUS_64_HEX_DIGEST --settings=config.local_postgres_settings
```

Replace the example sequence and digest with the actual saved values. A mismatch returns a nonzero command exit status. A database-only check cannot detect a coordinated rollback of records and head to a previously valid prefix; the independent checkpoint detects rollback past that checkpoint. Events after the last externally saved checkpoint may still be lost undetected. Attackers with both the database and the signing key can forge signatures; independently protected checkpoints are important. Automatic external immutable storage, key rotation, encrypted backup, retention and alerting are separate work.

## Runtime behavior and incident handling

Every supported AuditLog model insert seals the persisted fields and advances a per-tenant authenticated head in the same database transaction. PostgreSQL row locks serialize concurrent supported writers. Normal model edits and deletes are refused. QuerySet updates, bulk writes, raw SQL and cascade operations can bypass model methods; verification detects changes to existing signed data, missing rows and unexpected unsealed rows when the head remains. This is tamper-evidence, not a database-level immutable storage guarantee. User deletion (`SET_NULL`) changes a signed actor ID and is intentionally reported as an integrity mismatch; prefer deactivation and plan retention/anonymization separately. Organization deletion cascades its chain, so the external checkpoint is essential for detecting deletion of the whole tenant. A full verification can hold the tenant chain lock; schedule large command-line checks for quiet periods. SQLite is not a substitute for PostgreSQL concurrent-write testing.

On `FAILED`, do not delete, repair, reseal or regenerate the signing key. Preserve the database snapshot, checkpoint and server logs; investigate through authorized platform security. `HEAD_OR_KEY_INVALID` can also mean misconfigured key, not necessarily an attacker. A missing/invalid head prevents normal new inserts for that chain; affected business transactions may fail rather than silently reset evidence. Record modifications with an otherwise valid head remain detectable on verification, and new normal audit inserts can continue. No automatic business shutdown or evidence rewriting is implemented. Existing audit permissions and export MFA remain unchanged.
