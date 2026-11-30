"""Platform-only containment and independent review. No reset/unlock capability."""
import logging

from django import forms
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .email_utils import send_with_google_apps_script
from .models import (AccountRecoveryRequest, AuthSession, MfaLoginChallenge, Organization,
                     PrivilegedAccountIncident, RefreshToken, StaffInvitation, User)
from .platform_mfa import platform_session_id, verify_platform_totp

logger = logging.getLogger(__name__)


def admin_targets():
    return User.objects.filter(role=User.Role.ADMIN, organization__isnull=False,
                               is_superuser=False, is_staff=False, is_active=True)


class IncidentForm(forms.Form):
    target = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    action = forms.ChoiceField(choices=[('LOCK', 'Emergency lock'), ('REVIEW', 'Confirm containment'), ('REJECT', 'Reject review')])
    note = forms.CharField(min_length=1, max_length=500, strip=True, widget=forms.Textarea(attrs={'rows': 2}))
    otp = forms.CharField(min_length=6, max_length=6, widget=forms.PasswordInput(attrs={'autocomplete':'one-time-code', 'inputmode':'numeric'}))


def notify_containment(incident_id):
    try:
        incident = PrivilegedAccountIncident.objects.select_related('user').get(pk=incident_id)
        subject = 'TechGear privileged account security alert'
        body = ('Your organization administrator account has been security locked and prior sessions revoked. '
                'Contact the platform security team through a trusted channel. No credentials or OTPs are required by email.')
        sent = False
        if settings.EMAIL_PROVIDER == 'apps_script':
            send_with_google_apps_script(incident.user, subject, body)
            sent = True
        elif settings.EMAIL_PROVIDER == 'smtp':
            sent = send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [incident.user.email], fail_silently=False) == 1
        PrivilegedAccountIncident.objects.filter(pk=incident_id).update(alert_sent=sent)
        if not sent:
            logger.warning('Privileged containment alert not delivered incident_id=%s', incident_id)
    except Exception:
        logger.warning('Privileged containment alert failed incident_id=%s', incident_id)


@transaction.atomic
def decide(request, site, data):
    """Return status and safe message. Errors return normally to persist failed MFA counts."""
    from .platform_admin import is_platform_identity
    action, key = data['action'], data['target']
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    if (reviewer and action not in ('REVIEW', 'REJECT')) or (not reviewer and action != 'LOCK'):
        return 403, 'This decision is not allowed for your role.'
    candidate = (PrivilegedAccountIncident.objects.filter(pk=key, resolved_at__isnull=True).first() if reviewer else
                 admin_targets().filter(pk=key).first())
    if not candidate:
        return 404, 'Account or incident unavailable.'
    target_id = candidate.user_id if reviewer else candidate.pk
    org_id = candidate.organization_id
    # Serialize staff invitation issuance/activation with containment using org-first order.
    if not Organization.objects.select_for_update().filter(pk=org_id).first():
        return 404, 'Organization unavailable.'
    actor = User.objects.select_for_update().filter(pk=request.user.pk).first()
    sid = platform_session_id(request, site.mfa_session_key)
    if not actor or not sid or not is_platform_identity(actor, site.expected_role):
        return 403, 'Verified platform authority required.'
    target = admin_targets().select_for_update().filter(pk=target_id, organization_id=org_id).first()
    if not target or actor.pk == target.pk:
        return 404, 'Account unavailable.'
    if reviewer:
        incident = PrivilegedAccountIncident.objects.select_for_update().filter(pk=key, user=target, organization_id=org_id, resolved_at__isnull=True).first()
        if not incident or incident.status != 'PENDING_REVIEW' or not target.security_locked_at or incident.locked_by_id == actor.pk:
            return 409, 'Incident is no longer awaiting independent review.'
    elif target.security_locked_at or PrivilegedAccountIncident.objects.filter(user=target, resolved_at__isnull=True).exists():
        return 409, 'Account is already locked.'
    if not verify_platform_totp(request.user, data['otp'], site.expected_role, action_session=sid):
        return 403, 'Invalid, expired, or previously used authenticator code. Use a fresh code.'
    now = timezone.now()
    if reviewer:
        incident.status = 'REVIEW_CONFIRMED' if action == 'REVIEW' else 'REVIEW_REJECTED'
        incident.reviewed_by, incident.reviewed_at, incident.review_note = actor, now, data['note']
        incident.save(update_fields=['status','reviewed_by','reviewed_at','review_note'])
    else:
        target.security_locked_at = now
        target.save(update_fields=['security_locked_at'])
        AuthSession.objects.filter(user=target, revoked_at__isnull=True).update(revoked_at=now)
        RefreshToken.objects.filter(user=target, revoked_at__isnull=True).update(revoked_at=now)
        MfaLoginChallenge.objects.filter(user=target).delete()
        invitations = StaffInvitation.objects.filter(organization_id=org_id, created_by=target, accepted_at__isnull=True, revoked_at__isnull=True).update(revoked_at=now)
        recoveries = AccountRecoveryRequest.objects.filter(organization_id=org_id, status__in=['PENDING_EMAIL','PENDING_REVIEW','PENDING_APPROVAL','APPROVED']).filter(Q(user=target) | Q(reviewed_by=target) | Q(decided_by=target)).update(status='EXPIRED', email_digest='', replacement_secret='', replacement_expires_at=None)
        incident = PrivilegedAccountIncident.objects.create(user=target, organization_id=org_id, locked_by=actor, reason=data['note'], revoked_invitations=invitations, expired_recoveries=recoveries)
        transaction.on_commit(lambda pk=incident.pk: notify_containment(pk))
    logger.info('Privileged incident decision incident_id=%s actor_id=%s action=%s', incident.pk, actor.pk, action)
    return 200, 'Decision recorded. Account remains locked.'


def incident_view(site):
    @require_http_methods(['GET', 'POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        error, status = '', 200
        if request.method == 'POST':
            form = IncidentForm(request.POST)
            if form.is_valid():
                status, error = decide(request, site, form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:privileged_incidents')
            else:
                status, error = 400, 'A valid target, decision, reason and six-digit code are required.'
        rows = PrivilegedAccountIncident.objects.select_related('user','organization','locked_by','reviewed_by').order_by('-id')[:100]
        targets = admin_targets().filter(security_locked_at__isnull=True).select_related('organization').order_by('email')[:500] if not reviewer else []
        return render(request, 'accounts/privileged_incidents.html', {**site.each_context(request),
            'title':'Privileged account incidents', 'reviewer':reviewer, 'targets':targets, 'incidents':rows, 'error':error}, status=status)
    return view
