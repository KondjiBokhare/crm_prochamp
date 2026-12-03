"""Staff onboarding without administrator-selected passwords."""
import secrets
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from .email_utils import send_with_google_apps_script
from .models import Organization, StaffInvitation, User
from .organization_invitation import digest_code
from .serializers import PAGE_PERMISSION_KEYS, split_display_name

STAFF_ROLES = {value for value, _ in User.Role.choices} - {User.Role.ADMIN, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER, User.Role.CUSTOMER}
STAFF_PERMISSIONS = set(PAGE_PERMISSION_KEYS) - {'userManagement', 'storefrontSettings', 'auditLogs'}


def authorized_issuer(user, organization_id):
    return (user.is_active and not user.security_locked_at and not user.is_superuser and not user.is_staff
            and user.role == User.Role.ADMIN and user.organization_id == organization_id
            and isinstance(user.crm_permissions, list) and 'userManagement' in user.crm_permissions)


def issue_staff_invitation(*, actor, email, name, role, permissions):
    if not actor.organization_id or not authorized_issuer(actor, actor.organization_id):
        raise ValidationError('Only an authorized organization administrator may invite staff.')
    if role not in STAFF_ROLES or not set(permissions) <= STAFF_PERMISSIONS:
        raise ValidationError('Invalid staff role or permissions.')
    email = email.strip().lower()
    code = secrets.token_urlsafe(32)
    try:
        with transaction.atomic():
            org = Organization.objects.select_for_update().get(pk=actor.organization_id)
            actor = User.objects.select_for_update().get(pk=actor.pk)
            if not authorized_issuer(actor, org.pk):
                raise ValidationError("Invitation issuer is no longer authorized.")
            now = timezone.now()
            if User.objects.filter(email__iexact=email).exists():
                raise ValidationError('This email is unavailable for a new staff account.')
            pending = StaffInvitation.objects.filter(organization=org, email=email, accepted_at__isnull=True, revoked_at__isnull=True)
            pending.filter(expires_at__lte=now).update(revoked_at=now)
            if pending.exists():
                raise ValidationError('An active invitation already exists for this email.')
            invite = StaffInvitation.objects.create(organization=org, email=email, name=name, role=role,
                permissions=sorted(set(permissions)), created_by=actor, token_digest=digest_code(code), expires_at=now+timedelta(hours=24))
    except IntegrityError as exc:
        raise ValidationError('An invitation could not be created; please retry.') from exc
    return invite, code


def deliver_staff_invitation(invite, code):
    url = settings.STAFF_INVITATION_URL
    if not url or (not settings.DEBUG and not url.startswith('https://')):
        raise ValidationError('A secure staff activation URL must be configured.')
    subject = 'TechGear staff invitation'
    message = f'You have been invited to join {invite.organization.name} as {invite.role}.\n\nOpen {url}\nEnter this one-time activation code:\n{code}\n\nChoose your own password. This code expires after 24 hours. Do not share it.'
    if settings.EMAIL_PROVIDER == 'apps_script':
        return send_with_google_apps_script(SimpleNamespace(email=invite.email, pk=invite.pk), subject, message)
    if settings.EMAIL_PROVIDER != 'smtp' or send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [invite.email], fail_silently=False) != 1:
        raise ValidationError('Invitation email could not be sent.')


def accept_staff_invitation(*, code, password):
    invalid = 'This invitation is invalid, expired or already used.'
    if not settings.STAFF_INVITATION_URL or len(code) > 128:
        raise ValidationError(invalid)
    try:
        with transaction.atomic():
            candidate = StaffInvitation.objects.filter(token_digest=digest_code(code)).first()
            if candidate is None:
                raise ValidationError(invalid)
            org = Organization.objects.select_for_update().get(pk=candidate.organization_id)
            invite = StaffInvitation.objects.select_for_update().get(pk=candidate.pk)
            issuer = User.objects.select_for_update().get(pk=invite.created_by_id)
            now = timezone.now()
            if (invite.accepted_at or invite.revoked_at or invite.expires_at <= now
                or not authorized_issuer(issuer, org.pk) or invite.role not in STAFF_ROLES
                or not isinstance(invite.permissions, list) or not set(invite.permissions) <= STAFF_PERMISSIONS
                or User.objects.filter(email__iexact=invite.email).exists()):
                raise ValidationError(invalid)
            first, last = split_display_name(invite.name)
            user = User(email=invite.email, first_name=first, last_name=last, organization=org, role=invite.role,
                        crm_permissions=invite.permissions, is_active=True, is_superuser=False, is_staff=False)
            validate_password(password, user=user)
            user.set_password(password)
            user.save(force_insert=True)
            invite.accepted_at = now
            invite.accepted_user = user
            invite.save(update_fields=['accepted_at', 'accepted_user'])
            from crm.models import AuditLog
            AuditLog.objects.create(organization=org, user=user, action='CREATE', entity_type='User', entity_id=str(user.pk), description='Staff account activated by invitation.')
            return user
    except IntegrityError as exc:
        raise ValidationError(invalid) from exc
