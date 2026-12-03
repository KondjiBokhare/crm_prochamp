"""One-time invitation for initial organization administrator provisioning."""
import hashlib
import secrets
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone

from .email_utils import send_with_google_apps_script
from .models import Organization, OrganizationAdminInvitation, User


def digest_code(code):
    return hashlib.sha256(code.encode('utf-8')).hexdigest()


def issue_invitation(*, organization, email, actor):
    from .platform_admin import is_platform_admin
    if not is_platform_admin(actor):
        raise ValidationError('Only a platform administrator may issue an invitation.')
    email = email.strip().lower()
    validate_email(email)
    code = secrets.token_urlsafe(32)
    try:
        with transaction.atomic():
            organization = Organization.objects.select_for_update().get(pk=organization.pk)
            if User.objects.filter(organization=organization, role=User.Role.ADMIN).exists():
                raise ValidationError('This organization already has an administrator.')
            if User.objects.filter(email__iexact=email).exists():
                raise ValidationError('This email already belongs to an account.')
            now = timezone.now()
            pending = OrganizationAdminInvitation.objects.filter(
                organization=organization, accepted_at__isnull=True, revoked_at__isnull=True,
            )
            pending.filter(expires_at__lte=now).update(revoked_at=now)
            if pending.exists():
                raise ValidationError('An unexpired invitation already exists for this organization.')
            invitation = OrganizationAdminInvitation.objects.create(
                organization=organization, email=email, created_by=actor,
                token_digest=digest_code(code), expires_at=now + timedelta(hours=24),
            )
    except IntegrityError as exc:
        raise ValidationError('An invitation already exists; please refresh.') from exc
    return invitation, code


def deliver_invitation(invitation, code):
    url = settings.ORGANIZATION_INVITATION_URL
    if not url or (not settings.DEBUG and not url.startswith('https://')):
        raise ValidationError('A secure invitation activation URL must be configured.')
    subject = 'TechGear organization administrator invitation'
    message = (
        f'You have been invited to administer {invitation.organization.name}.\n\n'
        f'Open {url}\nEnter this one-time activation code:\n{code}\n\n'
        'Choose your own password. The code expires after 24 hours. '
        'Do not share this code. If you did not expect this invitation, ignore it.'
    )
    if settings.EMAIL_PROVIDER == 'apps_script':
        return send_with_google_apps_script(SimpleNamespace(email=invitation.email, pk=invitation.pk), subject, message)
    if settings.EMAIL_PROVIDER != 'smtp':
        raise ValidationError('Unsupported email provider.')
    if send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [invitation.email], fail_silently=False) != 1:
        raise ValidationError('Invitation email could not be sent.')


def accept_invitation(*, code, password):
    invalid = 'This invitation is invalid, expired or already used.'
    if not settings.PLATFORM_ADMIN_ENABLED or len(code) > 128:
        raise ValidationError(invalid)
    try:
        with transaction.atomic():
            candidate = OrganizationAdminInvitation.objects.filter(token_digest=digest_code(code)).first()
            if candidate is None:
                raise ValidationError(invalid)
            # Same lock ordering as issuance; serialize organization provisioning.
            organization = Organization.objects.select_for_update().get(pk=candidate.organization_id)
            invitation = OrganizationAdminInvitation.objects.select_for_update().get(pk=candidate.pk)
            now = timezone.now()
            if invitation.accepted_at or invitation.revoked_at or invitation.expires_at <= now:
                raise ValidationError(invalid)
            if User.objects.filter(organization=organization, role=User.Role.ADMIN).exists() or User.objects.filter(email__iexact=invitation.email).exists():
                raise ValidationError(invalid)
            user = User(email=invitation.email, organization=organization, role=User.Role.ADMIN,
                        is_staff=False, is_superuser=False, is_active=True,
                        crm_permissions=['userManagement'])
            validate_password(password, user=user)
            user.set_password(password)
            user.save(force_insert=True)
            invitation.accepted_at = now
            invitation.accepted_user = user
            invitation.save(update_fields=['accepted_at', 'accepted_user'])
            return user
    except IntegrityError as exc:
        raise ValidationError(invalid) from exc
