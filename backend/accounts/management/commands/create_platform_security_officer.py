import logging
import sys
from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from accounts.models import User


class Command(BaseCommand):
    help = "Create an independent platform security officer from a private operator console."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)

    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError("Use a private interactive operator terminal.")
        email = options["email"].strip().lower()
        try:
            validate_email(email)
        except ValidationError as exc:
            raise CommandError("Invalid email address.") from exc
        if User.objects.filter(email__iexact=email).exists():
            raise CommandError("Account already exists. Existing users are not promoted.")
        user = User(email=email, role=User.Role.PLATFORM_SECURITY_OFFICER, organization=None,
                    is_staff=True, is_superuser=False, is_active=True, crm_permissions=[])
        password = getpass("Platform security officer password: ")
        if password != getpass("Confirm password: "):
            raise CommandError("Passwords do not match.")
        if len(password) < 14:
            raise CommandError("Platform password must be at least 14 characters.")
        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc
        user.set_password(password)
        try:
            with transaction.atomic():
                user.save(force_insert=True)
        except IntegrityError as exc:
            raise CommandError("Could not create account; email may already exist.") from exc
        logging.getLogger(__name__).warning("Platform security officer provisioned user_id=%s", user.pk)
        self.stdout.write(self.style.SUCCESS("Independent platform security officer created. Enroll the authenticator before sign-in."))
