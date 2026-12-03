
# ============================================================
# Django imports
# ============================================================

import uuid

from django.conf import settings

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.utils import timezone

class UserManager(BaseUserManager):
    """Manage creation of email-based users and superusers."""

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Email is required")

        email = email.strip().lower()

        user = self.model(
            email=email,
            **extra_fields,
        )

        user.set_password(password)
        user.save(using=self._db)

        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("role", "ADMIN")

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True")

        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True")

        if extra_fields.get("is_active") is not True:
            raise ValueError("Superuser must have is_active=True")

        return self.create_user(
            email=email,
            password=password,
            **extra_fields,
        )


# ============================================================
# Organization model
# ============================================================

class Organization(models.Model):
    """Represent an organization or tenant in the CRM."""

    name = models.CharField(
        max_length=150,
        unique=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Organization"
        verbose_name_plural = "Organizations"

    def __str__(self):
        return self.name


# ============================================================
# User model
# ============================================================

class User(AbstractUser):
    """Custom user authenticated using a unique email address."""

    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        PLATFORM_ADMIN = "PLATFORM_ADMIN", "Platform Admin"
        PLATFORM_SECURITY_OFFICER = "PLATFORM_SECURITY_OFFICER", "Platform Security Officer"
        CUSTOMER = "CUSTOMER", "Customer"
        SALES = "SALES", "Sales"
        MARKETING = "MARKETING", "Marketing"
        SUPPORT = "SUPPORT", "Support"
        OPERATIONS = "OPERATIONS", "Operations"
        MANAGEMENT = "MANAGEMENT", "Management"
        ANALYST = "ANALYST", "Analyst"
        FINANCE = "FINANCE", "Finance"

    # Remove username-based authentication.
    username = None

    email = models.EmailField(unique=True)

    role = models.CharField(
        max_length=32,
        choices=Role.choices,
        default=Role.CUSTOMER,
    )

    organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        related_name="users",
        null=True,
        blank=True,
    )

    crm_permissions = models.JSONField(
    default=list,
    blank=True,
    )

    security_locked_at = models.DateTimeField(null=True, blank=True, editable=False)
    security_recovery_approver = models.BooleanField(default=False, editable=False)
    approval_authorities = models.JSONField(default=dict, blank=True)
    # Null inherits the platform ceiling; tenant admins may only lower it.
    action_quota_limit = models.PositiveSmallIntegerField(null=True, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        ordering = ["email"]
        verbose_name = "User"
        verbose_name_plural = "Users"

    def __str__(self):
        return self.email


# ============================================================
# Refresh token model
# ============================================================

class AuthSession(models.Model):
    """Server-side session shared by rotating JWT pairs."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="auth_sessions")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    mfa_verified_at = models.DateTimeField(null=True, blank=True)
    customer_email_verified_at = models.DateTimeField(null=True, blank=True)


class TotpDevice(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="totp_device")
    encrypted_secret = models.TextField(editable=False)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_counter = models.BigIntegerField(default=-1)
    failure_count = models.PositiveSmallIntegerField(default=0)
    failure_window_started = models.DateTimeField(null=True, blank=True)
    enrollment_email_sent_at = models.DateTimeField(null=True, blank=True)


class MfaRecoveryCode(models.Model):
    """One-time backup credential bound to a confirmed authenticator device."""
    device = models.ForeignKey(TotpDevice, on_delete=models.CASCADE, related_name="recovery_codes")
    code_digest = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)


class MfaLoginChallenge(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mfa_login_challenge")
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    password_digest = models.CharField(max_length=64, editable=False)
    enrollment_email_digest = models.CharField(max_length=64, blank=True, default="", editable=False)
    expires_at = models.DateTimeField()


class RefreshToken(models.Model):
    """Store refresh-token identifiers and their revocation state."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="refresh_tokens",
    )

    session = models.ForeignKey(AuthSession, on_delete=models.CASCADE, null=True, blank=True, related_name="refresh_tokens")
    jti = models.UUIDField(unique=True)
    expires_at = models.DateTimeField()

    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["user", "revoked_at"],
                name="refresh_user_revoked_idx",
            ),
            models.Index(
                fields=["expires_at"],
                name="refresh_expires_idx",
            ),
        ]

    @property
    def is_revoked(self):
        return self.revoked_at is not None

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()

    @property
    def is_valid(self):
        return not self.is_revoked and not self.is_expired

    def __str__(self):
        return f"Refresh token for user {self.user_id}"


class OrganizationAdminInvitation(models.Model):
    """Initial organization admin provisioning; raw invitation codes are never stored."""

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='admin_invitations')
    email = models.EmailField()
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='issued_admin_invitations')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='accepted_admin_invitations')

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Organization admin invitation'
        verbose_name_plural = 'Organization admin invitations'
        constraints = [models.UniqueConstraint(fields=['organization'], condition=models.Q(accepted_at__isnull=True, revoked_at__isnull=True), name='one_pending_org_admin_invite')]

    def __str__(self):
        return f'{self.organization} — {self.email}'


class StaffInvitation(models.Model):
    """Organization-scoped invitation; only a digest of the activation code is stored."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='staff_invitations')
    email = models.EmailField()
    name = models.CharField(max_length=150)
    role = models.CharField(max_length=20, choices=[(value, label) for value, label in User.Role.choices if value != User.Role.PLATFORM_SECURITY_OFFICER])
    permissions = models.JSONField(default=list, blank=True)
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='issued_staff_invitations')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='accepted_staff_invitations')

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['organization', 'email'], condition=models.Q(accepted_at__isnull=True, revoked_at__isnull=True), name='one_pending_staff_invite')]


class OrganizationSecurityInvitation(models.Model):
    """Independent platform authorization for a new tenant security approver."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    email = models.EmailField()
    name = models.CharField(max_length=150)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    accepted_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    request_note = models.CharField(max_length=500)
    decision_note = models.CharField(max_length=500, blank=True, default='')
    status = models.CharField(max_length=16, choices=[(s, s) for s in ('PENDING', 'AUTHORIZED', 'REJECTED', 'EXPIRED', 'ACCEPTED')], default='PENDING')
    token_digest = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization'], condition=models.Q(status__in=['PENDING', 'AUTHORIZED']), name='one_open_org_security_invite')]
        ordering = ['-pk']


class AccountRecoveryRequest(models.Model):
    """Mailbox-verified intake only; never grants a CRM session."""
    class Status(models.TextChoices):
        PENDING_EMAIL = 'PENDING_EMAIL', 'Pending email verification'
        PENDING_REVIEW = 'PENDING_REVIEW', 'Pending independent review'
        PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending final security approval'
        APPROVED = 'APPROVED', 'Approved for recovery'
        COMPLETED = 'COMPLETED', 'Recovery completed'
        REJECTED = 'REJECTED', 'Rejected'
        EXPIRED = 'EXPIRED', 'Expired'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='account_recovery_requests')
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='account_recovery_requests')
    method = models.CharField(max_length=16, choices=[('BACKUP_CODE', 'Backup code'), ('ASSISTED', 'Assisted recovery')])
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING_EMAIL)
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    email_digest = models.CharField(max_length=64, editable=False)
    password_digest = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)

    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='reviewed_recovery_requests')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True, default='')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='decided_recovery_requests')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default='')

    replacement_secret = models.TextField(blank=True, default='', editable=False)
    replacement_sent_at = models.DateTimeField(null=True, blank=True)
    replacement_expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    security_incident = models.ForeignKey('AccountSecurityLock', on_delete=models.PROTECT, null=True, blank=True, related_name='recovery_requests', editable=False)


class AccountSecurityLock(models.Model):
    """One security incident; closed records remain available for audit."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='security_locks')
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    locked_at = models.DateTimeField(auto_now_add=True)
    lock_reason = models.CharField(max_length=500)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    requested_at = models.DateTimeField(null=True, blank=True)
    request_note = models.CharField(max_length=500, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    unlocked_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, default='LOCKED')
    alert_sent = models.BooleanField(default=False)
    unlock_alert_sent = models.BooleanField(default=False)
    requires_authenticator_reset = models.BooleanField(default=False)
    requires_password_reset = models.BooleanField(default=False)
    authenticator_reset_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)
    history = models.JSONField(default=list, editable=False)


class PrivilegedAccountIncident(models.Model):
    """Platform containment record. Review is not permission to unlock or reset."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='privileged_incidents')
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    locked_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=500)
    status = models.CharField(max_length=24, default='PENDING_REVIEW')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True)
    revoked_invitations = models.PositiveIntegerField(default=0)
    expired_recoveries = models.PositiveIntegerField(default=0)
    alert_sent = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user'], condition=models.Q(resolved_at__isnull=True), name='one_open_privileged_incident')]


class PrivilegedCredentialRecovery(models.Model):
    """Independent credential replacement for a contained organization admin."""
    incident = models.ForeignKey(PrivilegedAccountIncident, on_delete=models.PROTECT, related_name='credential_recoveries')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    request_note = models.CharField(max_length=500)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=24, default='PENDING_APPROVAL')
    account_digest = models.CharField(max_length=64, editable=False)
    locked_at = models.DateTimeField()
    token_digest = models.CharField(max_length=64, blank=True, editable=False, db_index=True)
    encrypted_secret = models.TextField(blank=True, editable=False)
    expires_at = models.DateTimeField(null=True, blank=True)
    failure_count = models.PositiveSmallIntegerField(default=0)
    completed_at = models.DateTimeField(null=True, blank=True)


class PrivilegedUnlockRequest(models.Model):
    """A distinct, auditable restoration decision bound to a completed reset."""
    recovery = models.ForeignKey(PrivilegedCredentialRecovery, on_delete=models.PROTECT, related_name='unlock_requests')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    request_note = models.CharField(max_length=500)
    credential_digest = models.CharField(max_length=64, editable=False)
    status = models.CharField(max_length=24, default='PENDING_APPROVAL')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['recovery'], condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_privileged_unlock')]


class StaffAccessChange(models.Model):
    """Structured evidence for successful access edits, not a rollback instruction."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    target = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    before = models.JSONField()
    after = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['organization', 'actor', 'created_at'], name='staff_access_org_actor_idx')]


class StaffAccessRollback(models.Model):
    """Independent authorization for restoring a single structured access edit."""
    incident = models.ForeignKey(PrivilegedAccountIncident, on_delete=models.PROTECT)
    change = models.ForeignKey(StaffAccessChange, on_delete=models.PROTECT, related_name='rollback_requests')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    request_note = models.CharField(max_length=500)
    target_role = models.CharField(max_length=32)
    status = models.CharField(max_length=24, default='PENDING_APPROVAL')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    applied_change = models.OneToOneField(StaffAccessChange, on_delete=models.PROTECT, null=True, blank=True, related_name='applied_rollback')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['change'], condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_staff_rollback'),
                       models.UniqueConstraint(fields=['change'], condition=models.Q(status='APPROVED'), name='one_applied_staff_rollback')]


class StaffAccountRemediation(models.Model):
    """Independent suspension of an account linked to an accepted suspect invitation."""
    incident = models.ForeignKey(PrivilegedAccountIncident, on_delete=models.PROTECT)
    invitation = models.ForeignKey(StaffInvitation, on_delete=models.PROTECT)
    target = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    request_note = models.CharField(max_length=500)
    target_role = models.CharField(max_length=32)
    target_email = models.EmailField()
    status = models.CharField(max_length=24, default='PENDING_APPROVAL')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['invitation'], condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_staff_remediation'),
                       models.UniqueConstraint(fields=['invitation'], condition=models.Q(status='APPROVED'), name='one_applied_staff_remediation')]


class StaffAccountRestoration(models.Model):
    """Independent transfer from inactive suspension to restricted credential recovery."""
    remediation = models.ForeignKey(StaffAccountRemediation, on_delete=models.PROTECT, related_name='restorations')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    request_note = models.CharField(max_length=500)
    account_digest = models.CharField(max_length=64, editable=False)
    status = models.CharField(max_length=24, default='PENDING_APPROVAL')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    recovery_lock = models.OneToOneField(AccountSecurityLock, on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['remediation'], condition=models.Q(status='PENDING_APPROVAL'), name='one_pending_staff_restoration'),
                       models.UniqueConstraint(fields=['remediation'], condition=models.Q(status='APPROVED'), name='one_applied_staff_restoration')]


class TemporaryAdminGrant(models.Model):
    """Expiring emergency authority; never changes a user's permanent role."""
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    incident = models.ForeignKey(PrivilegedAccountIncident, on_delete=models.PROTECT)
    delegate = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='temporary_admin_grants')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    requested_at = models.DateTimeField(auto_now_add=True)
    request_note = models.CharField(max_length=500)
    account_digest = models.CharField(max_length=64, editable=False)
    status = models.CharField(max_length=24, default='PENDING_APPROVAL')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization'], condition=models.Q(status__in=['PENDING_APPROVAL', 'ACTIVE']), name='one_open_temporary_admin_grant')]


class PlatformOperatorRecovery(models.Model):
    """Trusted-console containment and independently verified credential rotation."""
    target = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='platform_operator_recoveries')
    target_role = models.CharField(max_length=32)
    locked_at = models.DateTimeField()
    reason = models.CharField(max_length=500)
    containment_summary = models.JSONField(default=dict)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    review_note = models.CharField(max_length=500, blank=True)
    recovered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['target'], condition=models.Q(recovered_at__isnull=True), name='one_open_platform_operator_recovery')]


class BreakGlassCodeUse(models.Model):
    """One-time consumption of an offline emergency credential; never stores plaintext."""
    digest = models.CharField(max_length=64, unique=True, editable=False)
    recovery = models.ForeignKey(PlatformOperatorRecovery, on_delete=models.PROTECT, related_name='break_glass_uses')
    used_at = models.DateTimeField(auto_now_add=True)


class CustomerEmailLogin(models.Model):
    """Single active email challenge and persistent per-account attempt budgets."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='customer_email_login')
    token_digest = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    code_digest = models.CharField(max_length=64, blank=True, default='', editable=False)
    password_digest = models.CharField(max_length=64, blank=True, default='', editable=False)
    expires_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    send_window_started = models.DateTimeField(null=True, blank=True)
    send_count = models.PositiveSmallIntegerField(default=0)
    failure_window_started = models.DateTimeField(null=True, blank=True)
    failure_count = models.PositiveSmallIntegerField(default=0)
