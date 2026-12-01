"""Restore a cleared employee only into a restricted, credential-reset-required lock."""
import json
import logging
from datetime import timedelta

from django import forms
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .incident_investigation import access_snapshot
from .mfa_service import digest, password_digest
from .models import (AccountRecoveryRequest, AccountSecurityLock, AuthSession, MfaLoginChallenge,
                     Organization, PrivilegedAccountIncident, RefreshToken, StaffAccessChange,
                     StaffAccountRemediation, StaffAccountRestoration, StaffInvitation, TotpDevice, User)
from .permission_rollback import ORDINARY_ROLES
from .platform_mfa import platform_session_id, verify_platform_totp
from .staff_remediation import in_scope

logger = logging.getLogger(__name__)


class RestorationForm(forms.Form):
    target = forms.IntegerField(min_value=1, max_value=2**63-1)
    action = forms.ChoiceField(choices=[('REQUEST','Request'), ('APPROVE','Approve'), ('REJECT','Reject')])
    note = forms.CharField(min_length=1, max_length=500)
    otp = forms.CharField(min_length=6, max_length=6, strip=False)


def eligible(item, incident, invite, target, device):
    return bool(item and item.status == 'APPROVED' and item.decided_at and incident
        and incident.status == 'RESOLVED' and incident.resolved_at and item.incident_id == incident.pk
        and in_scope(invite, incident) and item.invitation_id == invite.pk and target
        and target.pk == item.target_id == invite.accepted_user_id and target.organization_id == incident.organization_id
        and target.email == item.target_email and target.email.casefold() == invite.email.casefold()
        and target.role == item.target_role and target.role in ORDINARY_ROLES and not target.is_active
        and not target.is_staff and not target.is_superuser and not target.security_recovery_approver
        and not target.security_locked_at and device and device.confirmed_at
        and not AccountSecurityLock.objects.filter(user=target, unlocked_at__isnull=True).exists()
        and not StaffAccountRestoration.objects.filter(remediation=item,status='APPROVED').exists())


def snapshot(target, device):
    return digest(json.dumps([target.pk, target.organization_id, target.role, target.email, password_digest(target),
        device.encrypted_secret, device.confirmed_at.isoformat(), access_snapshot(target)], sort_keys=True))


@transaction.atomic
def decide(request, site, data):
    from .platform_admin import is_platform_identity
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    action = data['action']
    if (reviewer and action not in ('APPROVE','REJECT')) or (not reviewer and action != 'REQUEST'):
        return 403, 'Decision forbidden for this role.'
    candidate = StaffAccountRestoration.objects.filter(pk=data['target']).first() if reviewer else None
    preliminary = StaffAccountRemediation.objects.select_related('incident').filter(pk=candidate.remediation_id if candidate else (data['target'] if not reviewer else None)).first()
    if not preliminary or not Organization.objects.select_for_update().filter(pk=preliminary.incident.organization_id).exists():
        return 404, 'Suspension evidence unavailable.'
    ids = {request.user.pk, preliminary.target_id, preliminary.incident.user_id}
    if candidate:
        ids.add(candidate.requested_by_id)
    users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    incident = PrivilegedAccountIncident.objects.select_for_update().get(pk=preliminary.incident_id)
    item = StaffAccountRemediation.objects.select_for_update().get(pk=preliminary.pk)
    invite = StaffInvitation.objects.select_for_update().filter(pk=item.invitation_id).first()
    actor, target = users.get(request.user.pk), users.get(item.target_id)
    device = TotpDevice.objects.select_for_update().filter(user=target, confirmed_at__isnull=False).first() if target else None
    sid = platform_session_id(request,site.mfa_session_key)
    if not actor or not sid or not is_platform_identity(actor,site.expected_role):
        return 403, 'Verified platform authority required.'
    now = timezone.now()
    if reviewer:
        restoration = StaffAccountRestoration.objects.select_for_update().filter(pk=candidate.pk,remediation=item,status='PENDING_APPROVAL').first()
        if not restoration or restoration.requested_by_id == actor.pk:
            return 409, 'Request no longer pending or independent.'
        initiator = users.get(restoration.requested_by_id)
        if action == 'APPROVE' and (not initiator or not is_platform_identity(initiator,User.Role.PLATFORM_ADMIN)
            or restoration.requested_at + timedelta(hours=24) <= now):
            return 409, 'Expired request or revoked authority.'
    if action != 'REJECT':
        if not eligible(item,incident,invite,target,device):
            return 409, 'Resolved incident, unchanged inactive employee and enrolled authenticator required.'
        if reviewer and restoration.account_digest != snapshot(target,device):
            return 409, 'Account changed since restoration was requested.'
        if not reviewer and StaffAccountRestoration.objects.filter(remediation=item,status='PENDING_APPROVAL',requested_at__gt=now-timedelta(hours=24)).exists():
            return 409, 'An outstanding restoration request already exists.'
    if not verify_platform_totp(request.user,data['otp'],site.expected_role,action_session=sid):
        return 403, 'Fresh authenticator code required.'
    if not reviewer:
        StaffAccountRestoration.objects.filter(remediation=item,status='PENDING_APPROVAL').update(status='EXPIRED')
        restoration = StaffAccountRestoration.objects.create(remediation=item,requested_by=actor,request_note=data['note'],account_digest=snapshot(target,device))
    else:
        restoration.status = 'APPROVED' if action == 'APPROVE' else 'REJECTED'
        restoration.decided_by, restoration.decided_at, restoration.decision_note = actor,now,data['note']
        if action == 'APPROVE':
            before = access_snapshot(target)
            target.is_active, target.security_locked_at = True, now
            target.crm_permissions, target.approval_authorities = [], {}
            target.save(update_fields=['is_active','security_locked_at','crm_permissions','approval_authorities'])
            StaffAccessChange.objects.create(organization_id=incident.organization_id,actor=actor,target=target,before=before,after=access_snapshot(target))
            AuthSession.objects.filter(user=target,revoked_at__isnull=True).update(revoked_at=now)
            RefreshToken.objects.filter(user=target,revoked_at__isnull=True).update(revoked_at=now)
            MfaLoginChallenge.objects.filter(user=target).delete()
            device.recovery_codes.all().delete()
            AccountRecoveryRequest.objects.filter(user=target,status__in=['PENDING_EMAIL','PENDING_REVIEW','PENDING_APPROVAL','APPROVED']).update(status='EXPIRED',email_digest='',replacement_secret='',replacement_expires_at=None)
            restoration.recovery_lock = AccountSecurityLock.objects.create(user=target,organization_id=incident.organization_id,
                locked_by=actor,lock_reason='Independent staff restoration: '+data['note'][:460],requires_authenticator_reset=True,requires_password_reset=True,
                history=[{'action':'RESTORE_TO_LOCK','actor_id':actor.pk,'at':now.isoformat(),'note':'Credential replacement and independent tenant unlock required.'}])
        restoration.save(update_fields=['status','decided_by','decided_at','decision_note','recovery_lock'])
    logger.info('Staff restoration request_id=%s actor_id=%s action=%s',restoration.pk,actor.pk,action)
    return 200, 'Decision recorded.'


def restoration_view(site):
    @require_http_methods(['GET','POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        status,error = 200,''
        if request.method == 'POST':
            form = RestorationForm(request.POST)
            if form.is_valid():
                status,error = decide(request,site,form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:staff_restoration')
            else:
                status,error = 400,'Valid decision, note and OTP required.'
        rows=[]
        page=Paginator(StaffAccountRemediation.objects.filter(status='APPROVED',incident__status='RESOLVED',incident__resolved_at__isnull=False).select_related('incident','invitation','target').order_by('-pk'),25).get_page(request.GET.get('page'))
        if not reviewer:
            for item in page:
                device=TotpDevice.objects.filter(user=item.target,confirmed_at__isnull=False).first()
                rows.append({'item':item,'eligible':eligible(item,item.incident,item.invitation,item.target,device)})
        items=Paginator(StaffAccountRestoration.objects.select_related('remediation__incident__organization','requested_by','decided_by').order_by('-pk'),25).get_page(request.GET.get('requests_page'))
        response=render(request,'accounts/staff_restoration.html',{**site.each_context(request),'title':'Independent suspended staff restoration','reviewer':reviewer,'rows':rows,'page':page,'items':items,'error':error},status=status)
        response['Cache-Control']='no-store'
        return response
    return view
