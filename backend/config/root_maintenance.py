"""Process-local, bounded root maintenance; never activated by an environment flag."""
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class MaintenanceWindow:
    identifier: str
    login: str
    deadline: float
    monotonic_deadline: float
    audit_path: Path

    def active(self):
        return time.time() < self.deadline and time.monotonic() < self.monotonic_deadline

    def audit(self, event, **details):
        record = {'timestamp': datetime.now(timezone.utc).isoformat(),
                  'window': self.identifier, 'identity': self.login, 'event': event, **details}
        with self.audit_path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=True) + '\n')
            stream.flush()


# Only the dedicated interactive launcher sets this before Django initializes.
window = None


def open_window(login, minutes, reason, audit_path):
    global window
    if window is not None or type(minutes) is not int or not 1 <= minutes <= 10:
        raise ValueError('A single maintenance window of 1–10 minutes is allowed.')
    if not login or not 10 <= len(reason.strip()) <= 250:
        raise ValueError('Root login and a 10–250 character maintenance reason required.')
    candidate = MaintenanceWindow(uuid.uuid4().hex, login, time.time() + minutes * 60,
                                  time.monotonic() + minutes * 60, Path(audit_path))
    candidate.audit('opened', minutes=minutes, reason=reason.strip())
    window = candidate
    return candidate
