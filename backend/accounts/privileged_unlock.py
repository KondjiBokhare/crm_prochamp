"""Final independent restoration of a contained, credential-replaced organization admin."""
import logging
from datetime import timedelta

from django import forms
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .email_utils import send_with_google_apps_script
from .mfa_service import digest, password_digest
from .models import (AuthSession, MfaLoginChallenge, Organization, PrivilegedAccountIncident,
                     PrivilegedCredentialRecovery as Recovery, PrivilegedUnlockRequest as Unlock,
                     RefreshToken, TotpDevice, User)
from .platform_mfa import platform_session_id, verify_platform_totp
from .privileged_credentials import valid_target

logger = logging.getLogger(__name__)


class UnlockForm(forms.Form):
    target = forms.IntegerField(min_value=1)
    action = forms.ChoiceField(choices=[('REQUEST','Request unlock'), ('APPROVE','Approve unlock'), ('REJECT','Reject unlock')])
    note = forms.CharField(min_length=1, max_length=500)
    otp = forms.CharField(min_length=6, max_length=6, strip=False)


def snapshot(user, device):
    return digest(f'{password_digest(user)}:{device.encrypted_secret}:{device.confirmed_at.isoformat()}')


def notify_restoration(user_id, incident_id):
    try:
        user = User.objects.get(pk=user_id)
        subject = 'TechGear administrator account restored'
        body = ('Your administrator security lock was independently lifted after credential replacement. '
                'Use your new password and authenticator for a fresh login. Prior sessions remain revoked. '
                'If unexpected, contact platform security immediately through a trusted channel.')
        if settings.EMAIL_PROVIDER == 'apps_script':
            send_with_google_apps_script(user, subject, body)
        elif settings.EMAIL_PROVIDER == 'smtp' and send_mail(subject, body, settings.DEFAULT_FROM_EMAIL,[user.email],fail_silently=False)==1:
            return
        else:
            logger.warning('Privileged unlock alert not delivered incident_id=%s',incident_id)
    except Exception:
        logger.warning('Privileged unlock alert failed incident_id=%s',incident_id)


@transaction.atomic
def decide(request, site, data):
    from .platform_admin import is_platform_identity
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    action = data['action']
    if (reviewer and action not in ('APPROVE','REJECT')) or (not reviewer and action != 'REQUEST'):
        return 403, 'Decision forbidden for this role.'
    candidate = Unlock.objects.filter(pk=data['target']).first() if reviewer else None
    recovery_id = candidate.recovery_id if candidate else (data['target'] if not reviewer else None)
    preliminary = Recovery.objects.select_related('incident').filter(pk=recovery_id).first()
    if not preliminary:
        return 404, 'Recovery unavailable.'
    if not Organization.objects.select_for_update().filter(pk=preliminary.incident.organization_id).first():
        return 404, 'Organization unavailable.'
    ids = {preliminary.incident.user_id, request.user.pk, preliminary.requested_by_id, preliminary.decided_by_id}
    if candidate:
        ids.add(candidate.requested_by_id)
    users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    actor, user = users.get(request.user.pk), users.get(preliminary.incident.user_id)
    incident = PrivilegedAccountIncident.objects.select_for_update().filter(pk=preliminary.incident_id).first()
    recovery = Recovery.objects.select_for_update().filter(pk=recovery_id, incident=incident).first()
    sid = platform_session_id(request, site.mfa_session_key)
    if not actor or not sid or not is_platform_identity(actor,site.expected_role):
        return 403, 'Verified platform authority required.'
    if not valid_target(user,incident) or not recovery or recovery.status != 'COMPLETED' or not recovery.completed_at or recovery.locked_at != user.security_locked_at:
        return 409, 'Current containment and completed credential replacement are required.'
    device = TotpDevice.objects.select_for_update().filter(user=user,confirmed_at__isnull=False).first()
    if not device or device.confirmed_at != recovery.completed_at or recovery.account_digest == password_digest(user):
        return 409, 'Credential replacement no longer matches the account.'
    maker, checker = users.get(recovery.requested_by_id), users.get(recovery.decided_by_id)
    if not maker or not checker or maker.pk == checker.pk or not is_platform_identity(maker,User.Role.PLATFORM_ADMIN) or not is_platform_identity(checker,User.Role.PLATFORM_SECURITY_OFFICER):
        return 409, 'Original recovery authorities are no longer eligible.'
    now = timezone.now()
    fingerprint = snapshot(user,device)
    if reviewer:
        item = Unlock.objects.select_for_update().filter(pk=candidate.pk,recovery=recovery,status='PENDING_APPROVAL').first()
        initiator = users.get(candidate.requested_by_id)
        if (not item or not initiator or initiator.pk == actor.pk or not is_platform_identity(initiator,User.Role.PLATFORM_ADMIN)
                or item.credential_digest != fingerprint or item.requested_at + timedelta(hours=24) <= now):
            return 409, 'Unlock request expired or no longer eligible.'
    else:
        if Unlock.objects.filter(recovery=recovery,status='PENDING_APPROVAL',requested_at__gt=now-timedelta(hours=24)).exists():
            return 409, 'An outstanding unlock request already exists.'
    if not verify_platform_totp(request.user,data['otp'],site.expected_role,action_session=sid):
        return 403, 'Fresh authenticator code required.'
    if not reviewer:
        Unlock.objects.filter(recovery=recovery,status='PENDING_APPROVAL').update(status='EXPIRED')
        item = Unlock.objects.create(recovery=recovery,requested_by=actor,request_note=data['note'],credential_digest=fingerprint)
    else:
        item.status = 'APPROVED' if action == 'APPROVE' else 'REJECTED'
        item.decided_by,item.decided_at,item.decision_note = actor,now,data['note']
        item.save(update_fields=['status','decided_by','decided_at','decision_note'])
        if action == 'APPROVE':
            # Never resurrect any previous session or issue a new one here.
            AuthSession.objects.filter(user=user,revoked_at__isnull=True).update(revoked_at=now)
            RefreshToken.objects.filter(user=user,revoked_at__isnull=True).update(revoked_at=now)
            MfaLoginChallenge.objects.filter(user=user).delete()
            Recovery.objects.filter(incident=incident,status__in=['PENDING_APPROVAL','AUTHORIZED','SETUP']).update(status='EXPIRED',token_digest='',encrypted_secret='',expires_at=None)
            user.security_locked_at = None
            user.save(update_fields=['security_locked_at'])
            incident.status,incident.resolved_at = 'RESOLVED',now
            incident.save(update_fields=['status','resolved_at'])
            transaction.on_commit(lambda uid=user.pk,iid=incident.pk:notify_restoration(uid,iid))
    logger.info('Privileged unlock decision request_id=%s actor_id=%s action=%s',item.pk,actor.pk,action)
    return 200, 'Decision recorded.'


def unlock_view(site):
    @require_http_methods(['GET','POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        status,error = 200,''
        if request.method == 'POST':
            form = UnlockForm(request.POST)
            if form.is_valid():
                status,error = decide(request,site,form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:privileged_unlock')
            else:
                status,error = 400,'Valid decision, note and OTP required.'
        recoveries = Recovery.objects.filter(status='COMPLETED',incident__status='REVIEW_CONFIRMED',incident__resolved_at__isnull=True,incident__user__security_locked_at__isnull=False).select_related('incident__user','incident__organization').order_by('-pk')[:100] if not reviewer else []
        items = Unlock.objects.select_related('recovery__incident__user','recovery__incident__organization','requested_by','decided_by').order_by('-pk')[:100]
        return render(request,'accounts/privileged_unlock.html',{**site.each_context(request),'title':'Privileged account unlock','reviewer':reviewer,'recoveries':recoveries,'items':items,'error':error},status=status)
    return view
