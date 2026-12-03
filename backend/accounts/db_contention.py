"""Recognize transient SQLite writer contention without masking other DB errors."""
from django.db import connection


def is_sqlite_write_contention(exc):
    return connection.vendor == 'sqlite' and any(
        phrase in str(exc).lower() for phrase in (
            'database is locked', 'database table is locked', 'database schema is locked',
        )
    )
