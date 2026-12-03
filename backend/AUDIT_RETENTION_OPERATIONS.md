# Audit retention review and secure archival management

The current v1 chain verifies from sequence 1 and encrypted backups contain complete chains. Removing even a verified, archived prefix would invalidate verification and the next backup. **No automatic deletion, truncation, resealing, archive expiry, or legal-hold release is implemented.** All rows remain retained. Retention-age counts are planning indicators, not authorization to erase data. This operator-only command has no HTTP endpoint or staff grants.

Choose a retention period approved by the organization (365 days below is an example, not a legal requirement). Preserve investigation/legal holds and separate archive/signing keys according to the organization's policy. Obtain the latest trusted encrypted backup from separately protected storage as described in `AUDIT_BACKUP_OPERATIONS.md`. Do not select a convenient older archive or initialize a new baseline to bypass a failure.

From backend with the PostgreSQL and `AUDIT_BACKUP_KEY` environment configured:

```bash
python manage.py review_audit_retention --organization-id 1 --trusted-backup ~/TechGearProtectedBackups/audit-002.enc --retention-days 365 --archive-interval-days 1 --settings=config.local_postgres_settings
```

The command authenticates every archived record, captures a verified live snapshot under the existing chain-head lock, compares the external checkpoint, then emits one JSON report containing aggregate counts only. UTC cutoffs include records exactly at the cutoff. The archive interval measures the age of unarchived signed records, not file modification time or elapsed time since an upload. The snapshot is bounded by existing full-backup limits (100,000 records and 64 MiB JSON); empty, invalid or oversized chains fail closed.

- `ARCHIVE_CURRENT`: all snapshot records are covered by the trusted archive.
- `ARCHIVE_UPDATE_RECOMMENDED`: newer records are not covered, but no configured threshold has been reached.
- `ARCHIVE_UPDATE_REQUIRED`: unarchived records have reached the archive interval or retention age.
- `CLOCK_REVIEW_REQUIRED`: signed timestamps are in the future; investigate clock/evidence before acting.

`retention_age_archived_records` and `retention_age_unarchived_records` count rows at or beyond the retention period. `overdue_unarchived_records` counts those at or beyond the archive interval. `deletion_permitted` is always false. `--fail-if-action-required` makes overdue/clock states return a nonzero exit after printing the report, suitable for a separately configured operator scheduler. Verification errors always fail; they never create replacement archives. No scheduler or email delivery is installed.

If a backup update is required, run `backup_audit_logs` using the latest independently trusted archive as `--previous-backup`, publish to a new filename, verify the new archive against the database, then independently protect it and rerun this review. Never overwrite the previous trusted checkpoint. Use a quiet period for full snapshot verification; new writes can occur after the point-in-time report.

Future physical retention requires a separately designed and reviewed segmented-chain format with authenticated archive boundaries, a migration plan, durable legal-hold state, independent immutable storage, restore drills and approved deletion policy. Do not delete audit rows or archives using ad hoc SQL or file cleanup jobs. This release deliberately does not claim automatic physical retention or unlimited chain growth.
