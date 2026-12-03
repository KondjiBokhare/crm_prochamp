"""Run only after the documented readiness and network checks."""
import argparse
import os
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root-maintenance', action='store_true')
    parser.add_argument('--minutes', type=int, choices=range(1, 11), default=10)
    args = parser.parse_args()
    window = None
    if args.root_maintenance:
        from config.root_maintenance import open_window
        if not sys.stdin.isatty():
            parser.error('Root maintenance requires an interactive trusted console.')
        login = os.getenv('PRIVATE_ADMIN_ROOT_LOGIN', '').strip().lower()
        if not login:
            parser.error('Set PRIVATE_ADMIN_ROOT_LOGIN to the explicit root account email.')
        print('Root maintenance ONLY. Platform panels unavailable until normal restart.')
        if os.getenv('PRIVATE_ADMIN_ACCESS_MODE') == 'approved-devices':
            developer = os.getenv('PRIVATE_ADMIN_DEVELOPER_LOGIN', '').strip().lower()
            if not developer or developer not in {x.strip().lower() for x in os.getenv('PRIVATE_ADMIN_ALLOWED_LOGINS', '').split(',')}:
                parser.error('Set PRIVATE_ADMIN_DEVELOPER_LOGIN to an authorized developer network identity.')
            print('Developer-only root: verify exact-device grants and device approval.')
        print('Confirm verified network restrictions, root MFA replacement and signing-key security first.')
        reason = input('Maintenance reason (no secrets): ').strip()
        if input('Type OPEN ROOT to authorize this window: ') != 'OPEN ROOT':
            parser.error('Maintenance cancelled.')
        audit_dir = Path.home() / '.techgear-private-admin'
        audit_dir.mkdir(mode=0o700, exist_ok=True)
        window = open_window(login, args.minutes, reason, audit_dir / 'root-maintenance.jsonl')
        print(f'Root maintenance window {window.identifier}: maximum {args.minutes} minutes.')
    try:
        from waitress import serve
        from config.private_admin_wsgi import application
        serve(application, host='127.0.0.1', port=8765, threads=4,
              clear_untrusted_proxy_headers=False, expose_tracebacks=False,
              max_request_body_size=10 * 1024 * 1024)
    finally:
        if window is not None:
            window.audit('process_stopped')


if __name__ == '__main__':
    main()
