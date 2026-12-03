"""Provision only a new organization recovery officer, never promote an existing user."""
import logging
import secrets
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

from django import forms
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .email_utils import send_with_google_apps_script
from .invitation_forms import OrganizationActivationForm
from .models import Organization, OrganizationSecurityInvitation as Invitation, User, TotpDevice
from .organization_invitation import digest_code
from .platform_mfa import platform_session_id, verify_platform_totp
from .serializers import split_display_name

logger = logging.getLogger(__name__)
OPEN = ('PENDING', 'AUTHORIZED')
INVALID = 'This invitation is invalid, expired or already used.'


def activation_url():
    parsed = urlsplit(settings.STAFF_INVITATION_URL or '')
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path != '/staff/activate/' or parsed.hostname.endswith('.ts.net')
            or (parsed.scheme != 'https' and not (settings.DEBUG and parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1')))):
        raise ValidationError('Configure a trusted public HTTPS staff activation URL.')
    return urlunsplit((parsed.scheme, parsed.netloc, '/organization-security/activate/', '', ''))


def deliver(item, code):
    subject = 'TechGear Organization Security Officer invitation'
    message = (f'You have been independently authorized as Organization Security Officer for {item.organization.name}.\n\n'
               f'Open {activation_url()}\nEnter this single-use activation code:\n{code}\n\n'
               'Choose your own password. The invitation expires in 24 hours. Complete authenticator enrollment at your first sign-in. Never share this code.')
    if settings.EMAIL_PROVIDER == 'apps_script':
        send_with_google_apps_script(SimpleNamespace(email=item.email, pk=item.pk), subject, message)
    elif settings.EMAIL_PROVIDER != 'smtp' or send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [item.email], fail_silently=False) != 1:
        raise ValidationError('Invitation delivery failed.')


def audit(item, actor, event):
    from crm.models import AuditLog
    AuditLog.objects.create(organization_id=item.organization_id, user=actor, action='CREATE' if event == 'REQUESTED' else 'UPDATE',
                            entity_type='OrganizationSecurityInvitation', entity_id=str(item.pk),
                            description=f'Organization security officer invitation {event.lower()}.')


def available(org, email):
    # Do not silently replace an officer or promote a pre-existing account.
    return (not User.objects.filter(organization=org, security_recovery_approver=True).exists()
            and not User.objects.filter(email__iexact=email).exists())


class RequestForm(forms.Form):
    organization = forms.ModelChoiceField(queryset=Organization.objects.all())
    name = forms.CharField(max_length=150)
    email = forms.EmailField()
    note = forms.CharField(max_length=500, widget=forms.Textarea)
    otp = forms.CharField(min_length=6, max_length=6, widget=forms.PasswordInput(attrs={'autocomplete': 'one-time-code'}))


class ReviewForm(forms.Form):
    target = forms.IntegerField(min_value=1)
    action = forms.ChoiceField(choices=[('APPROVE', 'Approve'), ('REJECT', 'Reject')])
    note = forms.CharField(max_length=500, widget=forms.Textarea)
    otp = forms.CharField(min_length=6, max_length=6, widget=forms.PasswordInput(attrs={'autocomplete': 'one-time-code'}))


@transaction.atomic
def decide(request, site, data):
    from .platform_admin import is_platform_identity
    if not site.has_permission(request):
        return 403, 'Verified platform session required.'
    reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
    if not reviewer and site.expected_role != User.Role.PLATFORM_ADMIN:
        return 403, 'Forbidden.'
    candidate = Invitation.objects.filter(pk=data['target']).first() if reviewer else None
    org_id = candidate.organization_id if reviewer and candidate else (data['organization'].pk if not reviewer else None)
    org = Organization.objects.select_for_update().filter(pk=org_id).first()
    if not org:
        return 404, 'Organization or invitation not found.'
    ids = {request.user.pk}
    if candidate:
        ids.add(candidate.requested_by_id)
    users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    actor = users.get(request.user.pk)
    if not actor or not is_platform_identity(actor, site.expected_role):
        return 403, 'Platform authority required.'
    now = timezone.now()
    if reviewer:
        item = Invitation.objects.select_for_update().filter(pk=candidate.pk, organization=org, status='PENDING', expires_at__gt=now).first()
        maker = users.get(candidate.requested_by_id)
        if not item or not maker or maker.pk == actor.pk or not is_platform_identity(maker, User.Role.PLATFORM_ADMIN):
            return 409, 'A current independent request is required.'
        if data['action'] == 'APPROVE' and not available(org, item.email):
            return 409, 'Officer or email already exists. No replacement or promotion is permitted.'
    else:
        email = data['email'].strip().lower()
        if not available(org, email):
            return 409, 'Officer or email already exists. No replacement or promotion is permitted.'
        if Invitation.objects.filter(organization=org, status__in=OPEN, expires_at__gt=now).exists():
            return 409, 'An outstanding invitation already exists.'
    sid = platform_session_id(request, site.mfa_session_key)
    if not sid or not verify_platform_totp(request.user, data['otp'], site.expected_role, action_session=sid):
        return 403, 'Fresh authenticator code required.'
    if not reviewer:
        for old in Invitation.objects.select_for_update().filter(organization=org, status__in=OPEN, expires_at__lte=now):
            old.status, old.token_digest = 'EXPIRED', None
            old.save(update_fields=['status', 'token_digest'])
            audit(old, actor, 'EXPIRED')
        item = Invitation.objects.create(organization=org, email=email, name=data['name'], request_note=data['note'], requested_by=actor, expires_at=now+timedelta(hours=24))
        audit(item, actor, 'REQUESTED')
    elif data['action'] == 'REJECT':
        item.status, item.decided_by, item.decision_note, item.decided_at = 'REJECTED', actor, data['note'], now
        item.save(update_fields=['status', 'decided_by', 'decision_note', 'decided_at'])
        audit(item, actor, 'REJECTED')
    else:
        raw = secrets.token_urlsafe(32)
        # Failed delivery must not activate a token. Preserve the consumed OTP
        # while rolling back invitation changes and audit entries on mail failure.
        try:
            with transaction.atomic():
                item.status, item.decided_by, item.decision_note, item.decided_at = 'AUTHORIZED', actor, data['note'], now
                item.token_digest, item.expires_at = digest_code(raw), now+timedelta(hours=24)
                item.save(update_fields=['status', 'decided_by', 'decision_note', 'decided_at', 'token_digest', 'expires_at'])
                audit(item, actor, 'AUTHORIZED')
                deliver(item, raw)
        except Exception:
            logger.warning('Organization security invitation authorization failed invitation_id=%s', item.pk)
            return 503, 'Authorization or delivery failed. No invitation was activated; retry with fresh MFA.'
    return 200, 'Decision recorded.'


def invitation_view(site):
    @require_http_methods(['GET', 'POST'])
    @sensitive_post_parameters('otp')
    def view(request):
        if not site.has_permission(request):
            raise Http404
        reviewer = site.expected_role == User.Role.PLATFORM_SECURITY_OFFICER
        form = (ReviewForm if reviewer else RequestForm)(request.POST if request.method == 'POST' else None)
        status, error = 200, ''
        if request.method == 'POST':
            if form.is_valid():
                status, error = decide(request, site, form.cleaned_data)
                if status == 200:
                    return redirect(f'{site.name}:organization_security_invitation')
            else:
                status, error = 400, 'Complete all required fields.'
        items = Invitation.objects.select_related('organization', 'requested_by', 'decided_by')[:100]
        now = timezone.now()
        for item in items:
            item.display_status = 'EXPIRED' if item.status in OPEN and item.expires_at <= now else item.status
        return render(request, 'accounts/organization_security_invitation.html', {**site.each_context(request), 'title': 'Organization Security Officer invitations', 'reviewer': reviewer, 'form': form, 'items': items, 'error': error}, status=status)
    return view


def accept(*, code, password):
    from .platform_admin import is_platform_identity
    if not settings.PLATFORM_ADMIN_ENABLED or not isinstance(code, str) or len(code) != 43 or not code.isascii():
        raise ValidationError(INVALID)
    if not isinstance(password, str) or not 14 <= len(password) <= 128:
        raise ValidationError('Choose a password between 14 and 128 characters.')
    try:
        with transaction.atomic():
            candidate = Invitation.objects.filter(token_digest=digest_code(code), status='AUTHORIZED').first()
            if not candidate or not candidate.decided_by_id:
                raise ValidationError(INVALID)
            org = Organization.objects.select_for_update().get(pk=candidate.organization_id)
            users = {u.pk: u for u in User.objects.select_for_update().filter(pk__in=[candidate.requested_by_id, candidate.decided_by_id]).order_by('pk')}
            item = Invitation.objects.select_for_update().filter(pk=candidate.pk, token_digest=digest_code(code), status='AUTHORIZED').first()
            maker, checker = users.get(candidate.requested_by_id), users.get(candidate.decided_by_id)
            now = timezone.now()
            if (not item or item.expires_at <= now or not maker or not checker or maker.pk == checker.pk
                    or item.requested_by_id != maker.pk or item.decided_by_id != checker.pk
                    or not is_platform_identity(maker, User.Role.PLATFORM_ADMIN) or not is_platform_identity(checker, User.Role.PLATFORM_SECURITY_OFFICER)
                    or not all(TotpDevice.objects.filter(user=u, confirmed_at__isnull=False).exists() for u in (maker, checker))
                    or not available(org, item.email)):
                raise ValidationError(INVALID)
            first, last = split_display_name(item.name)
            user = User(email=item.email, first_name=first, last_name=last, organization=org, role=User.Role.MANAGEMENT,
                        is_active=True, is_staff=False, is_superuser=False, crm_permissions=[], approval_authorities={}, security_recovery_approver=True)
            validate_password(password, user=user)
            user.set_password(password)
            user.save(force_insert=True)
            item.status, item.token_digest, item.accepted_at, item.accepted_user = 'ACCEPTED', None, now, user
            item.save(update_fields=['status', 'token_digest', 'accepted_at', 'accepted_user'])
            audit(item, user, 'ACCEPTED')
            return user
    except IntegrityError as exc:
        raise ValidationError(INVALID) from exc


@never_cache
@csrf_protect
@require_http_methods(['GET', 'POST'])
@sensitive_post_parameters('code', 'password', 'confirm_password')
def activate(request):
    if not settings.PLATFORM_ADMIN_ENABLED:
        raise Http404
    form = OrganizationActivationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            accept(code=form.cleaned_data['code'], password=form.cleaned_data['password'])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return redirect(settings.FRONTEND_BASE_URL.rstrip('/') + '/login')
    response = render(request, 'accounts/organization_security_activation.html', {'form': form})
    response['Referrer-Policy'] = 'no-referrer'
    return response
