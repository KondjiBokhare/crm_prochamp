from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from django.db import OperationalError
from .db_contention import is_sqlite_write_contention
from django.shortcuts import render, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .invitation_forms import OrganizationActivationForm
from .models import StaffInvitation
from .permissions import IsOrganizationAdminWithCRMPagePermission
from .staff_invitation import STAFF_ROLES, STAFF_PERMISSIONS, issue_staff_invitation, deliver_staff_invitation, accept_staff_invitation
from .views import record_tenant_management_audit


from .action_quotas import StaffActionQuotaThrottle


class StaffInvitationSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=sorted(STAFF_ROLES))
    permissions = serializers.ListField(child=serializers.ChoiceField(choices=sorted(STAFF_PERMISSIONS)), max_length=len(STAFF_PERMISSIONS))

    def validate(self, data):
        if set(self.initial_data) - set(self.fields):
            raise serializers.ValidationError('Unexpected fields. Organization and password cannot be supplied.')
        return data


class StaffInvitationView(APIView):
    permission_classes = [IsAuthenticated, IsOrganizationAdminWithCRMPagePermission]
    crm_page_permission = 'userManagement'
    throttle_classes = [ScopedRateThrottle, StaffActionQuotaThrottle]
    throttle_scope = 'staff-invite'

    def post(self, request):
        if not settings.STAFF_INVITATION_URL:
            return Response({'detail': 'Staff invitations are not configured.'}, status=503)
        serializer = StaffInvitationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        from .action_mfa import require_action_mfa
        denied = require_action_mfa(request, "staff_invitation")
        if denied is not None:
            return denied
        try:
            invitation, code = issue_staff_invitation(actor=request.user, **serializer.validated_data)
        except DjangoValidationError as exc:
            return Response({'detail': exc.messages[0]}, status=400)
        try:
            deliver_staff_invitation(invitation, code)
        except Exception:
            StaffInvitation.objects.filter(pk=invitation.pk, accepted_at__isnull=True).update(revoked_at=timezone.now())
            return Response({'detail': 'Invitation delivery failed. Please retry.'}, status=502)
        record_tenant_management_audit(request, invitation.organization, 'CREATE', 'StaffInvitation', invitation.pk, 'Staff invitation sent.')
        return Response({'id': invitation.pk, 'status': 'PENDING', 'expires_at': invitation.expires_at}, status=status.HTTP_201_CREATED)


@never_cache
@sensitive_post_parameters('code', 'password', 'confirm_password')
@csrf_protect
@require_http_methods(['GET', 'POST'])
def activate_staff(request):
    if not settings.STAFF_INVITATION_URL:
        raise Http404
    form = OrganizationActivationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            accept_staff_invitation(code=form.cleaned_data['code'], password=form.cleaned_data['password'])
        except DjangoValidationError as exc:
            form.add_error(None, exc)
        except OperationalError as exc:
            if not is_sqlite_write_contention(exc):
                raise
            form.add_error(None, 'Another request is using the database. Check whether activation succeeded, then retry once if necessary.')
            return render(request, 'accounts/staff_activation.html', {'form': form}, status=409)
        else:
            request.session['staff_activated'] = True
            return redirect('staff-activated')
    return render(request, 'accounts/staff_activation.html', {'form': form})


@never_cache
@require_http_methods(['GET'])
def staff_activated(request):
    if not settings.STAFF_INVITATION_URL:
        raise Http404
    if not request.session.pop('staff_activated', False):
        return redirect('staff-activate')
    return render(request, 'accounts/staff_activation.html', {'activated': True, 'login_url': settings.FRONTEND_BASE_URL.rstrip('/') + '/login'})
