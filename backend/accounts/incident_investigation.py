"""Read-only incident evidence; no mutation, automatic attribution or rollback."""
from copy import deepcopy

from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_safe

from crm.models import AuditLog
from .models import PrivilegedAccountIncident, StaffAccessChange, StaffInvitation, User


def access_snapshot(user):
    # Only access configuration; never include password, token or MFA fields.
    return {'crm_permissions': deepcopy(user.crm_permissions),
            'approval_authorities': deepcopy(user.approval_authorities),
            'action_quota_limit': user.action_quota_limit}


def investigation_view(site):
    @require_safe
    def view(request):
        if not site.has_permission(request):
            raise Http404
        incidents = PrivilegedAccountIncident.objects.select_related('user', 'organization').order_by('-id')
        selected = request.GET.get('incident', '')
        context = {**site.each_context(request), 'title': 'Security incident investigation',
                   'incidents': Paginator(incidents, 25).get_page(request.GET.get('page'))}
        if selected:
            if not selected.isascii() or not selected.isdigit() or len(selected) > 18:
                raise Http404
            incident = get_object_or_404(incidents, pk=int(selected))
            # Attribute only to the recorded actor and organization before containment.
            # These are candidates for investigation, not proof of malicious behavior.
            scope = {'organization_id': incident.organization_id, 'created_at__lte': incident.locked_at}
            changes = StaffAccessChange.objects.filter(**scope, actor_id=incident.user_id).select_related('target').order_by('-created_at', '-pk')
            invitations = StaffInvitation.objects.filter(**scope, created_by_id=incident.user_id).order_by('-created_at', '-pk')
            legacy = AuditLog.objects.filter(**scope, user_id=incident.user_id, entity_type='User', action='UPDATE').order_by('-created_at', '-pk')
            change_page = Paginator(changes, 25).get_page(request.GET.get('changes'))
            evidence = []
            for change in change_page:
                # Do not display live configuration from a different tenant if a target moved.
                live = User.objects.filter(pk=change.target_id, organization_id=incident.organization_id).first()
                current = access_snapshot(live) if live else None
                if current is not None and "role" in change.after:
                    current["role"] = live.role
                evidence.append({'change': change, 'current': current,
                                 'matches_after': current is not None and current == change.after})
            context.update(incident=incident, evidence=evidence, change_page=change_page,
                           invitation_page=Paginator(invitations, 25).get_page(request.GET.get('invitations')),
                           audit_page=Paginator(legacy, 25).get_page(request.GET.get('audit')))
        response = render(request, 'accounts/incident_investigation.html', context)
        response['Cache-Control'] = 'no-store'
        return response
    return view
