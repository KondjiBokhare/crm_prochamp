"""Bounded emergency delegation with independent approval and live authorization."""
import json
from datetime import timedelta

from django import forms
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from .action_mfa import require_action_mfa
from .emergency_lock import notify, targets
from .incident_investigation import access_snapshot
from .mfa_service import digest, password_digest, reply
from .models import (AccountRecoveryRequest, AccountSecurityLock, AuthSession, MfaLoginChallenge,
                     Organization, PrivilegedAccountIncident, RefreshToken, TemporaryAdminGrant, TotpDevice, User)
from .platform_mfa import platform_session_id, verify_platform_totp
from .privileged_credentials import valid_target

REQUEST_LIFETIME = timedelta(hours=24)
GRANT_LIFETIME = timedelta(hours=4)


def eligible(user, org_id):
    return bool(user and user.organization_id == org_id and org_id and user.role == User.Role.MANAGEMENT
                and user.is_active and not user.security_locked_at and not user.is_staff and not user.is_superuser
                and not user.security_recovery_approver and user.crm_permissions == [] and user.approval_authorities == {})


def fingerprint(user, device):
    return digest(json.dumps([user.pk, user.organization_id, user.role, user.email, password_digest(user),
        device.encrypted_secret, device.confirmed_at.isoformat(), access_snapshot(user)], sort_keys=True))


def active(grant, user, now):
    from .platform_admin import is_platform_identity
    if not (grant and grant.status == 'ACTIVE' and grant.decided_at and grant.expires_at and grant.expires_at > now
            and not grant.revoked_at and grant.delegate_id == user.pk and eligible(user, grant.organization_id)
            and grant.incident.organization_id == grant.organization_id and valid_target(grant.incident.user, grant.incident)
            and grant.decided_by_id != grant.requested_by_id and grant.decided_by_id
            and is_platform_identity(grant.requested_by, User.Role.PLATFORM_ADMIN)
            and is_platform_identity(grant.decided_by, User.Role.PLATFORM_SECURITY_OFFICER)):
        return False
    device = TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).first()
    return bool(device and grant.account_digest == fingerprint(user, device))


def current_grant(user):
    if not eligible(user, user.organization_id):
        return None
    now = timezone.now()
    grant = TemporaryAdminGrant.objects.filter(delegate=user, organization_id=user.organization_id, status='ACTIVE', expires_at__gt=now).select_related('incident__user','requested_by','decided_by').first()
    return grant if active(grant, user, now) else None


def session_eligible(request, user, grant):
    payload = request.auth if isinstance(request.auth, dict) else {}
    return bool(grant and payload.get('sid') and AuthSession.objects.filter(pk=payload['sid'], user=user,
        revoked_at__isnull=True, expires_at__gt=timezone.now(), mfa_verified_at__gte=grant.decided_at).exists())


def revoke_sessions(user, now):
    AuthSession.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
    RefreshToken.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
    MfaLoginChallenge.objects.filter(user=user).delete()


class GrantForm(forms.Form):
    action = forms.ChoiceField(choices=[(x,x) for x in ('REQUEST','APPROVE','REJECT','REVOKE')])
    target = forms.IntegerField(min_value=1, max_value=2**63-1)
    incident = forms.IntegerField(min_value=1, max_value=2**63-1, required=False)
    note = forms.CharField(min_length=1, max_length=500)
    otp = forms.CharField(min_length=6, max_length=6, strip=False)


@transaction.atomic
def decide(request, site, data):
    from .platform_admin import is_platform_identity
    action = data['action']
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    if action != 'REVOKE' and ((reviewer and action not in ('APPROVE','REJECT')) or (not reviewer and action != 'REQUEST')):
        return 403, 'Decision forbidden for this role.'
    preliminary = TemporaryAdminGrant.objects.filter(pk=data['target']).first() if action != 'REQUEST' else None
    incident = PrivilegedAccountIncident.objects.filter(pk=preliminary.incident_id if preliminary else data.get('incident') if action == 'REQUEST' else None).first()
    if not incident or not Organization.objects.select_for_update().filter(pk=incident.organization_id).exists():
        return 404, 'Incident unavailable.'
    delegate_id = preliminary.delegate_id if preliminary else data['target']
    ids = {request.user.pk, delegate_id, incident.user_id}
    if preliminary:
        ids.add(preliminary.requested_by_id)
    users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    actor, delegate, owner = users.get(request.user.pk), users.get(delegate_id), users.get(incident.user_id)
    incident = PrivilegedAccountIncident.objects.select_for_update().get(pk=incident.pk)
    sid = platform_session_id(request, site.mfa_session_key)
    if not actor or not sid or not is_platform_identity(actor, site.expected_role):
        return 403, 'Verified platform authority required.'
    now = timezone.now()
    item = TemporaryAdminGrant.objects.select_for_update().filter(pk=preliminary.pk, incident=incident, organization_id=incident.organization_id).first() if preliminary else None
    if action != 'REQUEST' and not item:
        return 404, 'Grant unavailable.'
    if action in ('APPROVE','REJECT') and (item.status != 'PENDING_APPROVAL' or item.requested_by_id == actor.pk):
        return 409, 'Independent pending request required.'
    if action == 'REVOKE' and item.status not in ('PENDING_APPROVAL','ACTIVE'):
        return 409, 'Grant is already closed.'
    if action in ('REQUEST','APPROVE'):
        device = TotpDevice.objects.filter(user=delegate, confirmed_at__isnull=False).first() if delegate else None
        if not valid_target(owner, incident) or not eligible(delegate, incident.organization_id) or not device or delegate.pk == owner.pk:
            return 409, 'Confirmed active containment and a dedicated enrolled Management employee are required.'
        if action == 'APPROVE':
            initiator = users.get(item.requested_by_id)
            if (not initiator or not is_platform_identity(initiator, User.Role.PLATFORM_ADMIN)
                or item.requested_at + REQUEST_LIFETIME <= now or item.account_digest != fingerprint(delegate, device)):
                return 409, 'Expired request, changed delegate or revoked authority.'
    if not verify_platform_totp(request.user, data['otp'], site.expected_role, action_session=sid):
        return 403, 'Fresh authenticator code required.'
    if action == 'REQUEST':
        # Serialize provisioning per organization, and retire time-expired records only.
        # Invalid but unexpired grants must be explicitly revoked by an operator.
        open_rows = TemporaryAdminGrant.objects.filter(organization_id=incident.organization_id, status__in=['PENDING_APPROVAL','ACTIVE'])
        open_rows.filter(status='PENDING_APPROVAL', requested_at__lte=now-REQUEST_LIFETIME).update(status='EXPIRED')
        open_rows.filter(status='ACTIVE', expires_at__lte=now).update(status='EXPIRED')
        if open_rows.exists():
            return 409, 'Close the existing grant before requesting another.'
        TemporaryAdminGrant.objects.create(organization_id=incident.organization_id, incident=incident, delegate=delegate,
            requested_by=actor, request_note=data['note'], account_digest=fingerprint(delegate, device))
    elif action == 'REVOKE':
        item.status, item.revoked_by, item.revoked_at, item.revoke_note = 'REVOKED', actor, now, data['note']
        item.save(update_fields=['status','revoked_by','revoked_at','revoke_note'])
        if delegate:
            revoke_sessions(delegate, now)
    else:
        item.status = 'ACTIVE' if action == 'APPROVE' else 'REJECTED'
        item.decided_by, item.decided_at, item.decision_note = actor, now, data['note']
        if action == 'APPROVE':
            item.expires_at = now + GRANT_LIFETIME
            revoke_sessions(delegate, now)
        item.save(update_fields=['status','decided_by','decided_at','decision_note','expires_at'])
    return 200, 'Decision recorded.'


def grant_view(site):
    @require_http_methods(['GET','POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        status, error = 200, ''
        if request.method == 'POST':
            form = GrantForm(request.POST)
            if form.is_valid():
                status,error = decide(request,site,form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:temporary_admin')
            else:
                status,error = 400,'Valid decision, reason and fresh OTP required.'
        incidents = Paginator(PrivilegedAccountIncident.objects.filter(status='REVIEW_CONFIRMED', resolved_at__isnull=True).select_related('user','organization').order_by('-pk'),25).get_page(request.GET.get('page'))
        choices = []
        if not reviewer:
            for incident in incidents:
                if not valid_target(incident.user, incident):
                    continue
                people = User.objects.filter(organization_id=incident.organization_id,role=User.Role.MANAGEMENT,is_active=True,is_staff=False,is_superuser=False,security_recovery_approver=False,security_locked_at__isnull=True,crm_permissions=[],approval_authorities={},totp_device__confirmed_at__isnull=False).order_by('email')[:100]
                choices.append((incident, people))
        items = Paginator(TemporaryAdminGrant.objects.select_related('incident__user','delegate','organization','requested_by','decided_by').order_by('-pk'),25).get_page(request.GET.get('grants'))
        rows = [(item, active(item, item.delegate, timezone.now())) for item in items]
        response = render(request,'accounts/temporary_admin.html',{**site.each_context(request),'title':'Temporary emergency administration','reviewer':reviewer,'choices':choices,'incidents':incidents,'items':items,'rows':rows,'error':error},status=status)
        response['Cache-Control'] = 'no-store'
        return response
    return view


class TemporaryAdminView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        actor = request.user
        grant = current_grant(actor)
        if not session_eligible(request, actor, grant):
            raise PermissionDenied('Active temporary grant and fresh sign-in required.')
        page = Paginator(targets(actor).order_by('email'), 50).get_page(request.query_params.get('page'))
        return reply({'grant':grant.pk,'expires_at':grant.expires_at,'incident':grant.incident_id,'page':page.number,
                      'pages':page.paginator.num_pages,'staff':list(page.object_list.values('id','email','role','security_locked_at'))})

    def post(self, request):
        # Only containment; no staff creation, privilege escalation, recovery approval or unlock.
        actor = request.user
        grant = current_grant(actor)
        if not session_eligible(request, actor, grant):
            raise PermissionDenied('Active temporary grant and fresh sign-in required.')
        if not isinstance(request.data, dict) or set(request.data) != {'target', 'note'}:
            raise ValidationError('Only target and lock reason are supported.')
        pk, note = request.data.get('target'), request.data.get('note')
        if type(pk) is not int or not 1 <= pk <= 2**63-1 or not isinstance(note,str) or not 1 <= len(note.strip()) <= 500:
            raise ValidationError('A valid staff account and a reason are required.')
        if not targets(actor).filter(pk=pk).exists():
            raise NotFound()
        denied = require_action_mfa(request, 'temporary_admin_lock', force=True)
        if denied is not None:
            return denied
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=grant.organization_id)
            ids = {actor.pk, pk, grant.incident.user_id, grant.requested_by_id, grant.decided_by_id}
            users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
            actor, target = users.get(actor.pk), users.get(pk)
            live = TemporaryAdminGrant.objects.select_for_update().filter(pk=grant.pk).first()
            now = timezone.now()
            if not actor or not active(live,actor,now) or not session_eligible(request,actor,live):
                raise PermissionDenied('Temporary authority has ended or changed.')
            if not target or not targets(actor).filter(pk=pk).exists():
                raise NotFound()
            if target.security_locked_at or AccountSecurityLock.objects.filter(user=target,unlocked_at__isnull=True).exists():
                return reply({'detail':'Account already locked.'},409)
            target.security_locked_at = now
            target.save(update_fields=['security_locked_at'])
            revoke_sessions(target, now)
            AccountRecoveryRequest.objects.filter(user=target,status__in=['PENDING_EMAIL','PENDING_REVIEW','PENDING_APPROVAL','APPROVED']).update(status='EXPIRED',email_digest='',replacement_secret='',replacement_expires_at=None)
            lock = AccountSecurityLock.objects.create(user=target,organization_id=live.organization_id,locked_by=actor,
                lock_reason=note.strip(),history=[{'action':'TEMPORARY_ADMIN_LOCK','actor_id':actor.pk,'grant_id':live.pk,'at':now.isoformat(),'note':note.strip()}])
            transaction.on_commit(lambda item_id=lock.pk: notify(item_id))
        return reply({'detail':'Employee locked. Independent tenant unlock remains required.','lock_id':lock.pk},201)
