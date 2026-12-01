"""Open a real, already-issued registration link from the local mail spool."""
import re
import webbrowser
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from django.conf import settings
from django.core import signing
from django.core.management.base import BaseCommand, CommandError

from accounts.email_utils import read_email_verification_token
from accounts.models import User


def latest_registration_token(directory, email):
    """Decode MIME instead of copying raw mail headers or wrapped links."""
    paths = sorted(Path(directory).glob('*'), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in paths:
        if not path.is_file():
            continue
        # Django's file email backend separates multiple messages with hyphens.
        for raw in reversed(re.split(rb'(?m)^-{79}\r?$', path.read_bytes())):
            message = BytesParser(policy=policy.default).parsebytes(raw.strip())
            recipients = {address.lower() for _, address in getaddresses(message.get_all('To', []))}
            if email not in recipients or message.get('Subject') != 'Verify your TechGear account':
                continue
            part = message.get_body(preferencelist=('plain',))
            if part is None:
                raise CommandError('Latest registration email has no readable plain-text body.')
            for url in re.findall(r'https?://[^\s<>]+', part.get_content()):
                parsed = urlsplit(url)
                if parsed.path.rstrip('/') == '/verify-email':
                    tokens = parse_qs(parsed.query).get('token', [])
                    if len(tokens) == 1 and tokens[0]:
                        return tokens[0]
            raise CommandError('Latest registration email has no complete verification link. Resend it.')
    raise CommandError('No registration verification email found for this address. Resend it first.')


class Command(BaseCommand):
    help = 'Local only: validate and open an existing registration email link, without printing its token.'

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)

    def handle(self, *args, **options):
        if (settings.SETTINGS_MODULE not in {'config.local_settings', 'config.local_postgres_settings'} or not settings.DEBUG
                or settings.EMAIL_BACKEND != 'django.core.mail.backends.filebased.EmailBackend'):
            raise CommandError('This command is restricted to the local file-mail development environment.')
        email = options['email'].strip().lower()
        directory = Path(settings.EMAIL_FILE_PATH)
        if not directory.is_dir():
            raise CommandError('Local mail directory does not exist. Resend the registration email.')
        token = latest_registration_token(directory, email)
        try:
            user_id = read_email_verification_token(token)
        except signing.SignatureExpired:
            raise CommandError('Latest registration link expired. Request a fresh verification email.') from None
        except (signing.BadSignature, KeyError, TypeError, ValueError):
            raise CommandError('Latest registration link has an invalid signature. Check the email and local settings, then resend.') from None
        if not User.objects.filter(pk=user_id, email__iexact=email, role=User.Role.CUSTOMER,
                                   is_superuser=False, security_locked_at__isnull=True).exists():
            raise CommandError('Link does not match an eligible local customer account.')
        # Never follow arbitrary URLs from files or a production frontend setting.
        url = 'http://localhost:5173/verify-email?' + urlencode({'token': token})
        self.stdout.write(self.style.SUCCESS('Registration token signature and local customer match verified.'))
        if not webbrowser.open(url):
            raise CommandError('Could not open the browser. Start the local frontend and retry.')
        self.stdout.write('Opened local verification page. Complete verification there; no account was activated by this command.')
