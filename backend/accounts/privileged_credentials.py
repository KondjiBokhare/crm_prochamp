"""Dual-authorized password/TOTP replacement. Never unlocks or issues a session."""
import logging
import secrets
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

import pyotp
from cryptography.fernet import InvalidToken
from django import forms
from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .email_utils import send_with_google_apps_script
from .mfa_service import cipher, digest, enrollment_payload, password_digest
from .models import (AuthSession, MfaLoginChallenge, Organization, PrivilegedAccountIncident,
                     PrivilegedCredentialRecovery as Recovery, RefreshToken, TotpDevice, User)
from .platform_mfa import platform_session_id, verify_platform_totp

logger = logging.getLogger(__name__)
ACTIVE = ('PENDING_APPROVAL', 'AUTHORIZED', 'SETUP')


def valid_target(user, incident):
    return bool(user and incident and user.role == User.Role.ADMIN and user.is_active
                and not user.is_staff and not user.is_superuser and user.security_locked_at
                and user.organization_id == incident.organization_id and incident.user_id == user.pk
                and incident.status == 'REVIEW_CONFIRMED' and incident.resolved_at is None)


def clear(item, status):
    item.status = status
    item.token_digest = item.encrypted_secret = ''
    item.expires_at = None
    item.save(update_fields=['status', 'token_digest', 'encrypted_secret', 'expires_at'])


def recovery_email_url():
    """Use the configured public invitation origin, never the private request Host."""
    value = settings.ORGANIZATION_INVITATION_URL
    if not value or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value) or '\\' in value:
        raise ValueError('Invalid organization invitation URL.')
    parsed = urlsplit(value)
    # Accessing port also rejects malformed/out-of-range ports.
    port = parsed.port
    local_http = (settings.DEBUG and settings.ADMIN_GATEWAY_MODE == 'loopback'
                  and parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1'))
    if ((parsed.scheme != 'https' and not local_http) or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or '?' in value or '#' in value
            or parsed.path != '/organization-admin/activate/'
            or port == 0):
        raise ValueError('A trusted absolute organization invitation URL is required.')
    return urlunsplit((parsed.scheme, parsed.netloc, '/organization-admin/recover/', '', ''))


def deliver(user, raw):
    subject = 'TechGear authorized administrator recovery'
    try:
        url = recovery_email_url()
        body = ('Your organization administrator credential recovery has been independently authorized.\n'
                '1. Open the following TechGear recovery page in your browser:\n'
                f'{url}\n'
                '2. Enter this single-use recovery code on that page:\n\n'
                f'{raw}\n\n'
                '3. Set a new password and complete the new authenticator setup.\n'
                'The code expires in 15 minutes. Never share it with platform operators or anyone else.\n'
                'Your account will remain locked after credential replacement until a separate unlock approval is completed.\n'
                'If you did not request this recovery, contact your trusted security administrator.')
        if settings.EMAIL_PROVIDER == 'apps_script':
            send_with_google_apps_script(user, subject, body)
            return True
        if settings.EMAIL_PROVIDER == 'smtp':
            return send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False) == 1
    except Exception:
        logger.warning('Privileged recovery email failed user_id=%s', user.pk)
    return False


class DecisionForm(forms.Form):
    target = forms.IntegerField(min_value=1)
    action = forms.ChoiceField(choices=[('REQUEST', 'Request recovery'), ('APPROVE', 'Authorize recovery'), ('REJECT', 'Reject recovery')])
    note = forms.CharField(min_length=1, max_length=500)
    otp = forms.CharField(min_length=6, max_length=6, strip=False)


@transaction.atomic
def decide(request, site, data):
    from .platform_admin import is_platform_identity
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    action = data['action']
    if (reviewer and action not in ('APPROVE', 'REJECT')) or (not reviewer and action != 'REQUEST'):
        return 403, 'Decision forbidden for this role.'
    candidate = Recovery.objects.filter(pk=data['target']).first() if reviewer else None
    incident_id = candidate.incident_id if candidate else (data['target'] if not reviewer else None)
    preliminary = PrivilegedAccountIncident.objects.filter(pk=incident_id).first()
    if not preliminary:
        return 404, 'Incident unavailable.'
    if not Organization.objects.select_for_update().filter(pk=preliminary.organization_id).first():
        return 404, 'Organization unavailable.'
    ids = {preliminary.user_id, request.user.pk}
    if candidate:
        ids.add(candidate.requested_by_id)
    users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    actor, user = users.get(request.user.pk), users.get(preliminary.user_id)
    incident = PrivilegedAccountIncident.objects.select_for_update().filter(pk=incident_id).first()
    sid = platform_session_id(request, site.mfa_session_key)
    if not actor or not sid or not is_platform_identity(actor, site.expected_role):
        return 403, 'Verified platform authority required.'
    if not valid_target(user, incident):
        return 409, 'Confirmed containment and a locked administrator are required.'
    now = timezone.now()
    if reviewer:
        item = Recovery.objects.select_for_update().filter(pk=candidate.pk, incident=incident, status='PENDING_APPROVAL').first()
        maker = users.get(candidate.requested_by_id)
        if (not item or not maker or not is_platform_identity(maker, User.Role.PLATFORM_ADMIN)
                or maker.pk == actor.pk or item.account_digest != password_digest(user) or item.locked_at != user.security_locked_at
                or item.requested_at + timedelta(hours=24) <= now):
            return 409, 'Recovery request expired or no longer eligible.'
    else:
        if Recovery.objects.filter(incident=incident, status='COMPLETED').exists():
            return 409, 'Credentials already replaced; keep the account locked.'
        pending = Recovery.objects.filter(incident=incident, status='PENDING_APPROVAL', requested_at__gt=now-timedelta(hours=24)).exists()
        live = Recovery.objects.filter(incident=incident, status__in=['AUTHORIZED', 'SETUP'], expires_at__gt=now).exists()
        if pending or live:
            return 409, 'An outstanding recovery request already exists.'
    if not verify_platform_totp(request.user, data['otp'], site.expected_role, action_session=sid):
        return 403, 'Fresh authenticator code required.'
    if not reviewer:
        Recovery.objects.filter(incident=incident, status__in=ACTIVE).update(status='EXPIRED', token_digest='', encrypted_secret='', expires_at=None)
        item = Recovery.objects.create(incident=incident, requested_by=actor, request_note=data['note'],
            account_digest=password_digest(user), locked_at=user.security_locked_at)
    else:
        if action == 'APPROVE':
            raw = secrets.token_urlsafe(32)
            if not deliver(user, raw):
                return 503, 'Email delivery failed. No recovery code was activated; retry with a fresh OTP.'
            item.status, item.token_digest, item.expires_at = 'AUTHORIZED', digest(raw), timezone.now()+timedelta(minutes=15)
        else:
            item.status = 'REJECTED'
        item.decided_by, item.decided_at, item.decision_note = actor, timezone.now(), data['note']
        item.save(update_fields=['status','token_digest','expires_at','decided_by','decided_at','decision_note'])
    logger.info('Privileged credential recovery decision request_id=%s actor_id=%s action=%s', item.pk, actor.pk, action)
    return 200, 'Decision recorded.'


def credentials_view(site):
    @require_http_methods(['GET','POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        status, error = 200, ''
        if request.method == 'POST':
            form = DecisionForm(request.POST)
            if form.is_valid():
                status, error = decide(request, site, form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:privileged_credentials')
            else:
                status, error = 400, 'Valid decision, note and OTP required.'
        incidents = PrivilegedAccountIncident.objects.filter(status='REVIEW_CONFIRMED', resolved_at__isnull=True).select_related('user','organization') if not reviewer else []
        items = Recovery.objects.select_related('incident__user','incident__organization','requested_by','decided_by').order_by('-pk')[:100]
        return render(request, 'accounts/privileged_credentials.html', {**site.each_context(request), 'title':'Privileged credential recovery',
            'reviewer':reviewer, 'incidents':incidents, 'items':items, 'error':error}, status=status)
    return view


@transaction.atomic
def redeem(raw, stage, password='', otp=''):
    from .platform_admin import is_platform_identity
    if not isinstance(raw,str) or len(raw) != 43 or not raw.isascii():
        return 400, {'error':'Invalid or expired recovery code.'}
    hashed = digest(raw)
    candidate = Recovery.objects.filter(token_digest=hashed, status__in=['AUTHORIZED','SETUP']).select_related('incident').first()
    if not candidate or not candidate.decided_by_id:
        return 400, {'error':'Invalid or expired recovery code.'}
    if not Organization.objects.select_for_update().filter(pk=candidate.incident.organization_id).first():
        return 400, {'error':'Invalid or expired recovery code.'}
    ids = {candidate.incident.user_id, candidate.requested_by_id, candidate.decided_by_id}
    users = {u.pk:u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    user, maker, checker = (users.get(k) for k in (candidate.incident.user_id,candidate.requested_by_id,candidate.decided_by_id))
    incident = PrivilegedAccountIncident.objects.select_for_update().get(pk=candidate.incident_id)
    item = Recovery.objects.select_for_update().filter(pk=candidate.pk, token_digest=hashed).first()
    now = timezone.now()
    if (not item or not valid_target(user,incident) or len(ids)!=3 or not maker or not checker
        or item.requested_by_id != maker.pk or item.decided_by_id != checker.pk
        or not is_platform_identity(maker,User.Role.PLATFORM_ADMIN) or not is_platform_identity(checker,User.Role.PLATFORM_SECURITY_OFFICER)
        or item.account_digest != password_digest(user) or item.locked_at != user.security_locked_at
        or not item.expires_at or item.expires_at <= now or item.failure_count >= 5):
        return 400, {'error':'Invalid or expired recovery code. Contact platform security.'}
    try:
        box = cipher()
        if stage == 'START' and item.status == 'AUTHORIZED':
            item.encrypted_secret = box.encrypt(pyotp.random_base32().encode()).decode()
            result = enrollment_payload(user, SimpleNamespace(encrypted_secret=item.encrypted_secret), box)
            new_raw = secrets.token_urlsafe(32)
            item.token_digest, item.status = digest(new_raw), 'SETUP'
            item.expires_at = min(item.expires_at, now+timedelta(minutes=5))
            item.save(update_fields=['encrypted_secret','token_digest','status','expires_at'])
            return 200, {**result, 'setup':True, 'ticket':new_raw}
        if stage != 'COMPLETE' or item.status != 'SETUP':
            return 400, {'error':'Invalid or expired recovery code.'}
        totp = pyotp.TOTP(box.decrypt(item.encrypted_secret.encode()).decode())
    except (ValueError, InvalidToken):
        return 503, {'error':'Credential service unavailable.'}
    def retry(message):
        # Never re-display the authenticator seed; the browser retains its scanned entry.
        return 400, {'error':message, 'setup':True, 'ticket':raw}
    try:
        if not 14 <= len(password) <= 128 or check_password(password,user.password):
            raise ValidationError('Choose a new password of 14–128 characters, different from the previous password.')
        validate_password(password,user)
    except ValidationError as exc:
        return retry(' '.join(exc.messages))
    counter = int(now.timestamp())//30
    step = next((s for s in (counter,counter-1,counter+1) if len(otp)==6 and otp.isascii() and otp.isdigit() and constant_time_compare(totp.generate_otp(s),otp)),None)
    if step is None:
        item.failure_count += 1
        item.save(update_fields=['failure_count'])
        if item.failure_count >= 5:
            clear(item,'EXPIRED')
            return 429, {'error':'Too many attempts. Request new independent authorization.'}
        return retry('Invalid authenticator code.')
    user.set_password(password)
    user.save(update_fields=['password'])
    device, _ = TotpDevice.objects.update_or_create(user=user, defaults={'encrypted_secret':item.encrypted_secret,
        'confirmed_at':now,'last_counter':step,'failure_count':0,'failure_window_started':None,'enrollment_email_sent_at':None})
    device.recovery_codes.all().delete()
    AuthSession.objects.filter(user=user,revoked_at__isnull=True).update(revoked_at=now)
    RefreshToken.objects.filter(user=user,revoked_at__isnull=True).update(revoked_at=now)
    MfaLoginChallenge.objects.filter(user=user).delete()
    item.completed_at = now
    item.save(update_fields=['completed_at'])
    clear(item,'COMPLETED')
    logger.info('Privileged credentials replaced request_id=%s user_id=%s; account remains locked',item.pk,user.pk)
    return 200, {'completed':True}


@never_cache
@csrf_protect
@require_http_methods(['GET','POST'])
@sensitive_post_parameters('code','ticket','password','otp')
def recover_organization_admin(request):
    if not settings.PLATFORM_ADMIN_ENABLED:
        raise Http404
    status, context = 200, {}
    if request.method == 'POST':
        stage = request.POST.get('stage','')
        status, context = redeem(request.POST.get('code' if stage=='START' else 'ticket',''), stage,
                                 request.POST.get('password',''),request.POST.get('otp',''))
    response = render(request,'accounts/privileged_recovery.html',context,status=status)
    response['Referrer-Policy'] = 'same-origin'
    return response
