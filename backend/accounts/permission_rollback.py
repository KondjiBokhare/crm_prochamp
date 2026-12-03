"""Restore only an eligible recorded edit, after two independent MFA decisions."""
import logging
from datetime import timedelta

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .approval_authorities import validate_authorities
from .incident_investigation import access_snapshot
from .models import (AuthSession, MfaLoginChallenge, Organization, PrivilegedAccountIncident,
                     RefreshToken, StaffAccessChange, StaffAccessRollback, User)
from .platform_mfa import platform_session_id, verify_platform_totp
from .privileged_credentials import valid_target
from .serializers import PAGE_PERMISSION_KEYS

logger = logging.getLogger(__name__)
ORDINARY_ROLES = {'SALES', 'MARKETING', 'SUPPORT', 'OPERATIONS', 'MANAGEMENT', 'ANALYST', 'FINANCE'}


class RollbackForm(forms.Form):
    target = forms.IntegerField(min_value=1, max_value=2**63-1)
    incident = forms.IntegerField(min_value=1, max_value=2**63-1)
    action = forms.ChoiceField(choices=[('REQUEST','Request'), ('APPROVE','Approve'), ('REJECT','Reject')])
    note = forms.CharField(min_length=1, max_length=500)
    otp = forms.CharField(min_length=6, max_length=6, strip=False)


def in_scope(change, incident):
    return bool(change and incident and change.organization_id == incident.organization_id
                and change.actor_id == incident.user_id and change.target_id != incident.user_id
                and change.created_at <= incident.locked_at)


def valid_snapshot(target, value):
    # Department-transfer evidence includes role; the access-only rollback must
    # not restore pre-transfer privileges or change department.
    if not isinstance(value, dict) or set(value) != {'crm_permissions','approval_authorities','action_quota_limit'}:
        return False
    pages, grants, quota = value['crm_permissions'], value['approval_authorities'], value['action_quota_limit']
    if (not isinstance(pages, list) or any(not isinstance(p, str) or p not in PAGE_PERMISSION_KEYS or p in {'userManagement', 'auditLogs'} for p in pages)
            or (quota is not None and (type(quota) is not int or not 1 <= quota <= settings.ACTION_QUOTA_TOTAL_LIMIT))):
        return False
    try:
        validate_authorities(target, grants, pages)
    except ValidationError:
        return False
    return True


def eligible(change, incident, admin, target):
    if (not valid_target(admin, incident) or not in_scope(change, incident) or not target
            or target.organization_id != incident.organization_id or target.pk != change.target_id
            or target.role not in ORDINARY_ROLES or not target.is_active or target.is_superuser
            or target.is_staff or target.security_recovery_approver):
        return False
    if not valid_snapshot(target, change.before) or change.before == change.after or access_snapshot(target) != change.after:
        return False
    # Latest tracked edit only, including rollback events. Prevent tracked A->B->A stale restoration.
    latest = StaffAccessChange.objects.filter(target_id=target.pk).order_by('-created_at','-pk').values_list('pk',flat=True).first()
    return latest == change.pk and not StaffAccessRollback.objects.filter(change=change,status='APPROVED').exists()


@transaction.atomic
def decide(request, site, data):
    from .platform_admin import is_platform_identity
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    action = data['action']
    if (reviewer and action not in ('APPROVE','REJECT')) or (not reviewer and action != 'REQUEST'):
        return 403, 'Decision forbidden for this role.'
    candidate = StaffAccessRollback.objects.filter(pk=data['target'],incident_id=data['incident']).first() if reviewer else None
    if reviewer and not candidate:
        return 404, 'Rollback request unavailable.'
    change_id = candidate.change_id if reviewer else data['target']
    preliminary = PrivilegedAccountIncident.objects.filter(pk=data['incident']).first()
    if not preliminary or not Organization.objects.select_for_update().filter(pk=preliminary.organization_id).first():
        return 404, 'Incident unavailable.'
    change = StaffAccessChange.objects.filter(pk=change_id).first()
    if not in_scope(change,preliminary):
        return 404, 'Evidence unavailable for this incident.'
    ids = {request.user.pk, preliminary.user_id, change.target_id}
    if candidate:
        ids.add(candidate.requested_by_id)
    users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    incident = PrivilegedAccountIncident.objects.select_for_update().get(pk=preliminary.pk)
    change = StaffAccessChange.objects.select_for_update().get(pk=change_id)
    actor, admin, target = users.get(request.user.pk), users.get(incident.user_id), users.get(change.target_id)
    sid = platform_session_id(request,site.mfa_session_key)
    if not actor or not sid or not is_platform_identity(actor,site.expected_role):
        return 403, 'Verified platform authority required.'
    if not in_scope(change,incident):
        return 404, 'Evidence unavailable.'
    now = timezone.now()
    if reviewer:
        item = StaffAccessRollback.objects.select_for_update().filter(pk=candidate.pk,incident=incident,change=change,status='PENDING_APPROVAL').first()
        if not item or item.requested_by_id == actor.pk:
            return 409, 'Request no longer pending or independent.'
        initiator = users.get(item.requested_by_id)
        if action == 'APPROVE' and (not initiator or not is_platform_identity(initiator,User.Role.PLATFORM_ADMIN)
                or item.requested_at + timedelta(hours=24) <= now or not target or item.target_role != target.role):
            return 409, 'Request expired or authority/target changed.'
    if action != 'REJECT' and not eligible(change,incident,admin,target):
        return 409, 'Confirmed active containment and unchanged latest eligible staff access are required.'
    if not reviewer and StaffAccessRollback.objects.filter(change=change,status='PENDING_APPROVAL',requested_at__gt=now-timedelta(hours=24)).exists():
        return 409, 'An outstanding rollback request already exists.'
    if not verify_platform_totp(request.user,data['otp'],site.expected_role,action_session=sid):
        return 403, 'Fresh authenticator code required.'
    if not reviewer:
        StaffAccessRollback.objects.filter(change=change,status='PENDING_APPROVAL').update(status='EXPIRED')
        item = StaffAccessRollback.objects.create(incident=incident,change=change,requested_by=actor,
                request_note=data['note'],target_role=target.role)
    else:
        item.status = 'APPROVED' if action == 'APPROVE' else 'REJECTED'
        item.decided_by,item.decided_at,item.decision_note = actor,now,data['note']
        if action == 'APPROVE':
            previous = access_snapshot(target)
            for field,value in change.before.items():
                setattr(target,field,value)
            target.save(update_fields=['crm_permissions','approval_authorities','action_quota_limit'])
            item.applied_change = StaffAccessChange.objects.create(organization_id=incident.organization_id,
                    actor=actor,target=target,before=previous,after=access_snapshot(target))
            AuthSession.objects.filter(user=target,revoked_at__isnull=True).update(revoked_at=now)
            RefreshToken.objects.filter(user=target,revoked_at__isnull=True).update(revoked_at=now)
            MfaLoginChallenge.objects.filter(user=target).delete()
        item.save(update_fields=['status','decided_by','decided_at','decision_note','applied_change'])
    logger.info('Staff access rollback decision request_id=%s incident_id=%s actor_id=%s action=%s',item.pk,incident.pk,actor.pk,action)
    return 200, 'Decision recorded.'


def rollback_view(site):
    @require_http_methods(['GET','POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        status,error = 200,''
        if request.method == 'POST':
            form = RollbackForm(request.POST)
            if form.is_valid():
                status,error = decide(request,site,form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:permission_rollback')
            else:
                status,error = 400,'Valid decision, incident, note and OTP required.'
        incidents = PrivilegedAccountIncident.objects.filter(status='REVIEW_CONFIRMED',resolved_at__isnull=True).select_related('user','organization').order_by('-pk')
        selected = request.GET.get('incident','')
        rows,incident = [],None
        if selected:
            if not selected.isascii() or not selected.isdigit() or len(selected)>18:
                raise Http404
            incident = incidents.filter(pk=int(selected)).first()
            if not incident:
                raise Http404
            if not reviewer:
                changes = StaffAccessChange.objects.filter(organization_id=incident.organization_id,actor_id=incident.user_id,
                        created_at__lte=incident.locked_at).select_related('target').order_by('-created_at','-pk')
                page = Paginator(changes,25).get_page(request.GET.get('page'))
                rows = [{'change':c,'eligible':eligible(c,incident,incident.user,c.target)} for c in page]
            else:
                page = None
        else:
            page = None
        items = StaffAccessRollback.objects.select_related('incident__organization','change__target','requested_by','decided_by').order_by('-pk')
        if reviewer:
            items = items.filter(status__in=['PENDING_APPROVAL','APPROVED','REJECTED','EXPIRED'])
        if incident:
            items = items.filter(incident=incident)
        response = render(request,'accounts/permission_rollback.html',{**site.each_context(request),'title':'Independent staff access rollback',
            'reviewer':reviewer,'incidents':Paginator(incidents,25).get_page(request.GET.get('incidents_page')),'incident':incident,
            'rows':rows,'page':page,'items':Paginator(items,25).get_page(request.GET.get('requests_page')),'error':error},status=status)
        response['Cache-Control']='no-store'
        return response
    return view
