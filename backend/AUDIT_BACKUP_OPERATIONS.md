# Encrypted audit archives and independent checkpoints

## Trust boundary and prerequisites

This is a platform/operator CLI, not a CRM API or a new staff permission. Organization Admin continues to see only tenant audit UI, with export MFA unchanged. Apply the audit integrity and security alert migrations first. No new migration or frontend changes. Use the same historical audit signing key as migration 0020. Configure a separate high-entropy Fernet `AUDIT_BACKUP_KEY` in the operator's environment (generate with `Fernet.generate_key()` from the existing cryptography package). Store it in an approved secret manager and separately protect recovery copies of both encryption and historical signing secrets. Do not commit, paste into chat, pass on the command line, or place either key beside the backup. Key loss prevents recovery. Rotation is not automatic; preserve old keys and plan separately.

Archives contain the original signed fields, including historical descriptions, IP addresses and actor IDs. Credential redaction at the UI is not applied to archived raw evidence because that would invalidate signatures. Treat archives as sensitive personal/security information. Use a protected destination with restricted OS permissions (on Windows configure NTFS ACLs), ideally a separate backup account/storage boundary; never put the files in the repo, shared public folders or a web-served directory. File publication requires a filesystem supporting atomic hard links; if unsupported, the command fails rather than overwriting. On a local filesystem the command writes only ciphertext to a restricted temporary file, then publishes without replacement and verifies the written archive. Copy the archive to independently protected append-only/object-lock storage and verify that copy; this patch does not provision or enforce remote storage immutability. The temporary local directory must also be trusted.

## First backup and later backups

From backend, with the local PostgreSQL environment set and the encryption key supplied securely, choose an existing protected directory outside the repository. Examples below use `D:/TechGearProtectedBackups` in Git Bash; adapt to the actual destination. Do not use `--initialize` after the first trusted archive. An explicit initial baseline verifies signatures as they stand; it cannot establish authenticity before the original migration.

```bash
python manage.py backup_audit_logs --organization-id 1 --initialize --output D:/TechGearProtectedBackups/audit-001.enc --settings=config.local_postgres_settings
python manage.py verify_audit_backup --organization-id 1 --input D:/TechGearProtectedBackups/audit-001.enc --against-database --settings=config.local_postgres_settings
```

Retain the encrypted archive independently with its sequence/digest and tenant identity. For subsequent backups, retrieve the **latest** trusted archive from independent storage, not an arbitrary older local file:

```bash
python manage.py backup_audit_logs --organization-id 1 --previous-backup D:/TechGearProtectedBackups/audit-001.enc --output D:/TechGearProtectedBackups/audit-002.enc --settings=config.local_postgres_settings
```

The predecessor archive must decrypt and its complete original chain must verify. The current snapshot must contain that checkpoint at the exact sequence. Wrong tenant, changed records, missing head, rollback behind that checkpoint, wrong keys, corrupted ciphertext and existing output paths are rejected. Snapshot capture uses the existing tenant head lock and verifies the captured records against the signed head before encrypting. Schedule backups during quiet periods. Limits: 100,000 records and 64 MiB JSON per archive (whole snapshot in memory); oversized chains fail rather than truncate. Empty chains are not archived. These are full audit snapshots, not database backups; other CRM tables, security event counters and database metadata are not included.

## Recovery drill (read-only)

With the original signing key and encryption key, run `verify_audit_backup` without `--against-database` to authenticate/decrypt and verify every stored record in memory without querying audit tables. Django settings still need to load. With `--against-database` additionally verify the current live chain against the trusted checkpoint. A nonzero exit or I/O error must be investigated; don't reseal, delete or replace evidence. Preserve the failed file and original database. No automatic import or overwrite is supplied. Restore the full database in isolated staging from a separate verified database backup, then compare its chain to the trusted archive. Keep recovery access and backup keys separate from routine staff accounts.

Independent storage and correct checkpoint selection are essential: an attacker able to replace the external archive, or an operator reusing `--initialize` or selecting an older predecessor, can defeat rollback detection. Events after the last external checkpoint may be lost undetected. Archive verification does not prove that the live chain is intact unless compared. The app/DB signing-key compromise remains outside the database-only threat boundary. No automatic schedule, cloud upload, retention or deletion is enabled; these require operator-owned storage and policy. Existing application data is not changed by either command.
