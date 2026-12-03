"""Read-only, tenant-scoped approval dashboard; never an alternate write path."""
from datetime import datetime, time, timedelta, timezone as utc

from django.conf import settings
from django.db.models import Case, CharField, Count, Q, Value, When
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.approval_authorities import effective_authorities
from accounts.models import AuthSession
from .models import BusinessApprovalRequest as Approval
from .business_approvals import CategoryApprovalView
from .product_approvals import ProductApprovalView
from .inventory_approvals import InventoryApprovalView
from .coupon_approvals import CouponApprovalView
from . import order_fulfillment_approvals as orders, shipment_approvals as shipments
from . import return_approvals as returns, return_disposition as disposition
from .support_approvals import SupportApprovalView
from .review_approvals import ReviewApprovalView
from .campaign_approvals import CampaignApprovalView
from .lead_approvals import LeadApprovalView
from .communication_approvals import CommunicationApproval
from .segment_approvals import SegmentApprovalView
from .storefront_settings_approvals import StorefrontSettingsApproval
from .promotion_approvals import BannerApproval, PromotionApproval

# Use the same action allowlists as the real workspaces. No arbitrary module names.
WORKSPACES = (
    (CategoryApprovalView, None), (ProductApprovalView, None),
    (InventoryApprovalView, None), (disposition.DispositionApprovalView, disposition.enabled),
    (CouponApprovalView, None), (orders.FulfillmentApprovalView, orders.enabled),
    (shipments.ShipmentApprovalView, shipments.enabled), (returns.ReturnApprovalView, returns.enabled),
    (SupportApprovalView, None), (ReviewApprovalView, None), (CampaignApprovalView, None),
    (BannerApproval, None), (PromotionApproval, None), (SegmentApprovalView, None), (LeadApprovalView, None), (StorefrontSettingsApproval, None), (CommunicationApproval, None),
)
STATUSES = ('PENDING_REVIEW', 'PENDING_APPROVAL', 'APPLIED', 'REJECTED', 'EXPIRED')
PENDING = STATUSES[:2]


def dashboard_scope(user, now):
    """Admin metadata only; staff own history and current-stage queue metadata."""
    admin = (user.role == 'ADMIN' and isinstance(user.crm_permissions, list)
             and 'userManagement' in user.crm_permissions)
    grants = effective_authorities(user)
    if (not user.is_active or user.is_superuser or user.security_locked_at
            or user.security_recovery_approver or not user.organization_id
            or not (admin or grants)):
        raise PermissionDenied('Approval center access is required.')
    modules = {}
    scope = Q(pk__in=[])
    for view, policy in WORKSPACES:
        module = view.crm_page_permission
        stage = 'OVERVIEW' if admin else grants.get(module)
        if not stage or not getattr(settings, view.policy_setting, False) or (policy and not policy()):
            continue
        modules[module] = stage
        clause = Q(module=module, action__in=view.actions)
        if stage == 'MAKER':
            clause &= Q(maker_id=user.pk)
        elif stage == 'REVIEWER':
            clause &= (Q(reviewer_id=user.pk) | (Q(status='PENDING_REVIEW', expires_at__gt=now) & ~Q(maker_id=user.pk)))
        elif stage == 'APPROVER':
            clause &= (Q(approver_id=user.pk) | (Q(status='PENDING_APPROVAL', reviewer__isnull=False, expires_at__gt=now) & ~Q(maker_id=user.pk) & ~Q(reviewer_id=user.pk)))
        scope |= clause
    return Approval.objects.filter(organization_id=user.organization_id, status__in=STATUSES[:4]).filter(scope), modules, admin


class ApprovalCenterView(APIView):
    def get(self, request):
        now = timezone.now()
        user = request.user
        auth = request.auth if isinstance(request.auth, dict) else {}
        if not user.is_authenticated or not auth.get('sid') or not AuthSession.objects.filter(
                pk=auth['sid'], user=user, revoked_at__isnull=True, expires_at__gt=now,
                mfa_verified_at__isnull=False).exists():
            raise PermissionDenied('A live authenticator session is required.')
        rows, modules, admin = dashboard_scope(user, now)
        rows = rows.annotate(display_status=Case(
            When(status__in=PENDING, expires_at__lte=now, then=Value('EXPIRED')),
            default='status', output_field=CharField()))
        module_filter = request.query_params.get('module', '')
        status_filter = request.query_params.get('status', '')
        if module_filter and module_filter not in modules:
            raise ValidationError({'module': 'Unavailable module.'})
        if status_filter and status_filter not in STATUSES:
            raise ValidationError({'status': 'Invalid status.'})
        counts = dict.fromkeys(STATUSES, 0)
        by_module = {m: {'module': m, 'stage': stage, 'pending_review': 0, 'pending_approval': 0} for m, stage in modules.items()}
        for item in rows.values('module', 'display_status').annotate(total=Count('pk')):
            status, total = item['display_status'], item['total']
            counts[status] += total
            if status in PENDING:
                by_module[item['module']][status.lower()] += total
        # UTC calendar days, including today; submissions in the caller's visible scope.
        today = now.astimezone(utc.utc).date()
        days = {today - timedelta(days=i): 0 for i in range(6, -1, -1)}
        for item in rows.filter(created_at__gte=datetime.combine(min(days), time.min, tzinfo=utc.utc)).annotate(
                day=TruncDate('created_at', tzinfo=utc.utc)).values('day').annotate(total=Count('pk')):
            if item['day'] in days:
                days[item['day']] = item['total']
        filtered = rows
        if module_filter:
            filtered = filtered.filter(module=module_filter)
        if status_filter:
            filtered = filtered.filter(display_status=status_filter)
        paginator = PageNumberPagination()
        paginator.page_size = 25
        page = paginator.paginate_queryset(filtered.order_by('-created_at', '-pk').values(
            'id', 'module', 'action', 'display_status', 'created_at', 'expires_at'), request, view=self)
        # No proposal payload, PII, notes, payment details, actor IDs or decision endpoint.
        response = paginator.get_paginated_response(list(page))
        response.data.update({'overview': admin, 'counts': counts, 'modules': list(by_module.values()),
            'trend': [{'date': day.isoformat(), 'count': count} for day, count in days.items()],
            'as_of': now.isoformat()})
        response['Cache-Control'] = 'private, no-store'
        return response
