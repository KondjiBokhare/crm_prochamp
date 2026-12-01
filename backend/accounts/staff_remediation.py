"""Contain an accepted suspect invitation without deleting evidence or granting access."""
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

from .models import (AccountRecoveryRequest, AuthSession, MfaLoginChallenge, Organization,
                     PrivilegedAccountIncident, RefreshToken, StaffAccountRemediation, StaffInvitation, User)
from .permission_rollback import ORDINARY_ROLES
from .platform_mfa import platform_session_id, verify_platform_totp
from .privileged_credentials import valid_target

logger = logging.getLogger(__name__)


class RemediationForm(forms.Form):
    target = forms.IntegerField(min_value=1, max_value=2**63-1)
    incident = forms.IntegerField(min_value=1, max_value=2**63-1)
    action = forms.ChoiceField(choices=[('REQUEST','Request'), ('APPROVE','Approve'), ('REJECT','Reject')])
    note = forms.CharField(min_length=1, max_length=500)
    otp = forms.CharField(min_length=6, max_length=6, strip=False)


def in_scope(invite, incident):
    return bool(invite and incident and invite.organization_id == incident.organization_id
                and invite.created_by_id == incident.user_id and invite.accepted_user_id
                and invite.accepted_user_id != incident.user_id and invite.accepted_at
                and invite.created_at <= invite.accepted_at <= incident.locked_at)


def eligible(invite, incident, admin, target):
    return bool(valid_target(admin, incident) and in_scope(invite, incident) and target
                and target.pk == invite.accepted_user_id and target.organization_id == incident.organization_id
                and target.email.casefold() == invite.email.casefold() and target.role in ORDINARY_ROLES
                and target.is_active and not target.is_staff and not target.is_superuser
                and not target.security_recovery_approver
                and not StaffAccountRemediation.objects.filter(invitation=invite,status='APPROVED').exists())


@transaction.atomic
def decide(request, site, data):
    from .platform_admin import is_platform_identity
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    action = data['action']
    if (reviewer and action not in ('APPROVE','REJECT')) or (not reviewer and action != 'REQUEST'):
        return 403, 'Decision forbidden for this role.'
    candidate = StaffAccountRemediation.objects.filter(pk=data['target'],incident_id=data['incident']).first() if reviewer else None
    if reviewer and not candidate:
        return 404, 'Remediation request unavailable.'
    invite_id = candidate.invitation_id if reviewer else data['target']
    preliminary = PrivilegedAccountIncident.objects.filter(pk=data['incident']).first()
    if not preliminary or not Organization.objects.select_for_update().filter(pk=preliminary.organization_id).first():
        return 404, 'Incident unavailable.'
    invite = StaffInvitation.objects.select_for_update().filter(pk=invite_id).first()
    if not in_scope(invite,preliminary):
        return 404, 'Invitation evidence unavailable for this incident.'
    ids = {request.user.pk, preliminary.user_id, invite.accepted_user_id}
    if candidate:
        ids.add(candidate.requested_by_id)
    users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    incident = PrivilegedAccountIncident.objects.select_for_update().get(pk=preliminary.pk)
    actor, admin, target = users.get(request.user.pk), users.get(incident.user_id), users.get(invite.accepted_user_id)
    sid = platform_session_id(request,site.mfa_session_key)
    if not actor or not sid or not is_platform_identity(actor,site.expected_role):
        return 403, 'Verified platform authority required.'
    if not in_scope(invite,incident):
        return 404, 'Evidence unavailable.'
    now = timezone.now()
    if reviewer:
        item = StaffAccountRemediation.objects.select_for_update().filter(pk=candidate.pk,incident=incident,invitation=invite,status='PENDING_APPROVAL').first()
        if not item or item.requested_by_id == actor.pk:
            return 409, 'Request no longer pending or independent.'
        initiator = users.get(item.requested_by_id)
        if action == 'APPROVE' and (not initiator or not is_platform_identity(initiator,User.Role.PLATFORM_ADMIN)
                or item.requested_at + timedelta(hours=24) <= now or not target or item.target_id != target.pk
                or item.target_role != target.role or item.target_email != target.email):
            return 409, 'Request expired or authority/target changed.'
    if action != 'REJECT' and not eligible(invite,incident,admin,target):
        return 409, 'Confirmed active containment and eligible accepted staff invitation required.'
    if not reviewer and StaffAccountRemediation.objects.filter(invitation=invite,status='PENDING_APPROVAL',requested_at__gt=now-timedelta(hours=24)).exists():
        return 409, 'An outstanding suspension request already exists.'
    if not verify_platform_totp(request.user,data['otp'],site.expected_role,action_session=sid):
        return 403, 'Fresh authenticator code required.'
    if not reviewer:
        StaffAccountRemediation.objects.filter(invitation=invite,status='PENDING_APPROVAL').update(status='EXPIRED')
        item = StaffAccountRemediation.objects.create(incident=incident,invitation=invite,target=target,requested_by=actor,
                request_note=data['note'],target_role=target.role,target_email=target.email)
    else:
        item.status = 'APPROVED' if action == 'APPROVE' else 'REJECTED'
        item.decided_by,item.decided_at,item.decision_note = actor,now,data['note']
        if action == 'APPROVE':
            # Inactive rather than an ordinary security lock: tenant unlock/recovery cannot restore it.
            target.is_active = False
            target.save(update_fields=['is_active'])
            AuthSession.objects.filter(user=target,revoked_at__isnull=True).update(revoked_at=now)
            RefreshToken.objects.filter(user=target,revoked_at__isnull=True).update(revoked_at=now)
            MfaLoginChallenge.objects.filter(user=target).delete()
            AccountRecoveryRequest.objects.filter(user=target,status__in=['PENDING_EMAIL','PENDING_REVIEW','PENDING_APPROVAL','APPROVED']).update(
                status='EXPIRED',email_digest='',replacement_secret='',replacement_expires_at=None)
        item.save(update_fields=['status','decided_by','decided_at','decision_note'])
    logger.info('Staff remediation request_id=%s incident_id=%s actor_id=%s action=%s',item.pk,incident.pk,actor.pk,action)
    return 200, 'Decision recorded.'


def remediation_view(site):
    @require_http_methods(['GET','POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        status,error = 200,''
        if request.method == 'POST':
            form = RemediationForm(request.POST)
            if form.is_valid():
                status,error = decide(request,site,form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:staff_remediation')
            else:
                status,error = 400,'Valid decision, incident, note and OTP required.'
        incidents = PrivilegedAccountIncident.objects.filter(status='REVIEW_CONFIRMED',resolved_at__isnull=True).select_related('user','organization').order_by('-pk')
        selected = request.GET.get('incident','')
        rows,incident,page = [],None,None
        if selected:
            if not selected.isascii() or not selected.isdigit() or len(selected)>18:
                raise Http404
            incident = incidents.filter(pk=int(selected)).first()
            if not incident:
                raise Http404
            if not reviewer:
                invites = StaffInvitation.objects.filter(organization_id=incident.organization_id,created_by_id=incident.user_id,
                        created_at__lte=incident.locked_at,accepted_at__lte=incident.locked_at,accepted_user__isnull=False).order_by('-created_at','-pk')
                page = Paginator(invites,25).get_page(request.GET.get('page'))
                for invite in page:
                    target = User.objects.filter(pk=invite.accepted_user_id,organization_id=incident.organization_id).first()
                    rows.append({'invite':invite,'target':target,'eligible':eligible(invite,incident,incident.user,target)})
        items = StaffAccountRemediation.objects.select_related('incident__organization','requested_by','decided_by').order_by('-pk')
        if incident:
            items = items.filter(incident=incident)
        response = render(request,'accounts/staff_remediation.html',{**site.each_context(request),'title':'Suspicious staff account remediation',
            'reviewer':reviewer,'incidents':Paginator(incidents,25).get_page(request.GET.get('incidents_page')),'incident':incident,
            'rows':rows,'page':page,'items':Paginator(items,25).get_page(request.GET.get('requests_page')),'error':error},status=status)
        response['Cache-Control']='no-store'
        return response
    return view
