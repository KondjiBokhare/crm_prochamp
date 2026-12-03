"""Read-only retention assessment of an already verified audit snapshot."""
from datetime import datetime, timedelta, timezone

from .audit_backup_format import BackupError

MAX_RETENTION_DAYS = 36500


def validate_days(value, label):
    if type(value) is not int or not 1 <= value <= MAX_RETENTION_DAYS:
        raise BackupError(f'{label} must be an integer from 1 to {MAX_RETENTION_DAYS}.')
    return value


def retention_report(snapshot, checkpoint_sequence, *, retention_days, archive_interval_days, now):
    """Classify by signed UTC timestamps and verified external prefix coverage.

    Call only after authenticating the archive and the live snapshot against it.
    Retention eligibility is not permission to delete any row.
    """
    validate_days(retention_days, 'Retention days')
    validate_days(archive_interval_days, 'Archive interval days')
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise BackupError('Retention assessment requires a timezone-aware clock.')
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(days=retention_days)
    archive_cutoff = now - timedelta(days=archive_interval_days)
    rows = snapshot['records']
    if type(checkpoint_sequence) is not int or not 1 <= checkpoint_sequence <= len(rows):
        raise BackupError('Invalid verified archive coverage.')
    old_covered = old_uncovered = overdue = future = 0
    oldest_uncovered = None
    for row in rows:
        try:
            stamp = datetime.fromisoformat(row['created_at'])
            if stamp.utcoffset() is None:
                raise ValueError
            stamp = stamp.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            raise BackupError('Invalid signed audit timestamp.') from None
        covered = row['integrity_sequence'] <= checkpoint_sequence
        if stamp > now:
            future += 1
        if stamp <= cutoff:
            if covered:
                old_covered += 1
            else:
                old_uncovered += 1
        if not covered:
            if stamp <= archive_cutoff:
                overdue += 1
            if oldest_uncovered is None or stamp < oldest_uncovered:
                oldest_uncovered = stamp
    uncovered = len(rows) - checkpoint_sequence
    if future:
        state = 'CLOCK_REVIEW_REQUIRED'
    elif old_uncovered or overdue:
        state = 'ARCHIVE_UPDATE_REQUIRED'
    elif uncovered:
        state = 'ARCHIVE_UPDATE_RECOMMENDED'
    else:
        state = 'ARCHIVE_CURRENT'
    return {
        'organization_id': snapshot['organization_id'],
        'status': state,
        'checked_at': now.isoformat(),
        'retention_days': retention_days,
        'retention_cutoff': cutoff.isoformat(),
        'archive_interval_days': archive_interval_days,
        'archive_cutoff': archive_cutoff.isoformat(),
        'live_records': len(rows),
        'verified_archive_records': checkpoint_sequence,
        'unarchived_records': uncovered,
        'retention_age_archived_records': old_covered,
        'retention_age_unarchived_records': old_uncovered,
        'overdue_unarchived_records': overdue,
        'future_dated_records': future,
        'oldest_unarchived_at': oldest_uncovered.isoformat() if oldest_uncovered else None,
        'deletion_permitted': False,
    }
