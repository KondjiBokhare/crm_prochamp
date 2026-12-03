"""Allowlisted business proposals; category operations are the first adapter.

All state transitions and their audit records commit together. A reviewer never
executes a write. Final approval must revalidate the proposal and live grants.
"""
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, OperationalError, transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.action_mfa import require_action_mfa
from accounts.critical_action_limits import reserve_bulk_units, reserve_critical_execution
from accounts.db_contention import is_sqlite_write_contention
from accounts.approval_authorities import has_approval_authority, effective_authorities
from accounts.models import AuthSession, Organization, User
from accounts.permissions import HasCRMPagePermission
from .models import BusinessApprovalRequest as Approval, Category
from .approval_idempotency import request_identity, find_receipt, record_receipt
from .services import create_audit_log
from .storefront_utils import invalidate_storefront_cache

MODULE = 'categories'
ACTION = 'CREATE'
STATUS_ACTION = 'SET_STATUS'


class ApprovalConflict(APIException):
    status_code = 409
    default_detail = 'This proposal is no longer eligible for the requested action.'


def require_category_workflow():
    if settings.CATEGORY_CREATE_APPROVAL_REQUIRED:
        raise ApprovalConflict('Category changes require Maker submission, Reviewer verification and final Approver approval. Use /api/crm/approvals/categories/.')


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise ValidationError({
                'non_field_errors': ['Expected an object.']
            })

        unknown_fields = set(data) - set(self.fields)

        if unknown_fields:
            raise ValidationError({
                field: ['Unexpected input field.']
                for field in sorted(unknown_fields)
            })

        return super().to_internal_value(data)


class CategoryProposal(StrictSerializer):
    name = serializers.CharField(max_length=60)
    iconKey = serializers.CharField(max_length=32, allow_blank=True, default='package')
    active = serializers.BooleanField(default=True)


class CategoryStatusProposal(StrictSerializer):
    category_id = serializers.IntegerField(min_value=1)
    active = serializers.BooleanField()
    expected_active = serializers.BooleanField()


class SubmitProposal(StrictSerializer):
    action = serializers.ChoiceField(choices=(ACTION, STATUS_ACTION), default=ACTION)
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        cls = CategoryProposal if attrs['action'] == ACTION else CategoryStatusProposal
        serializer = cls(data=attrs['payload'])
        serializer.is_valid(raise_exception=True)
        attrs['payload'] = dict(serializer.validated_data)
        return attrs


class Decision(StrictSerializer):
    decision = serializers.ChoiceField(choices=('verify', 'approve', 'reject'))
    note = serializers.CharField(max_length=500)


def _eligible(user, org_id, stage, module=MODULE):
    return bool(user and not user.security_locked_at and not user.security_recovery_approver
                and has_approval_authority(user, organization_id=org_id, module=module, stage=stage))


def _stage(user, module=MODULE):
    if user.security_locked_at or user.security_recovery_approver:
        return None
    return effective_authorities(user).get(module)


def _live_actor(request, users, org_id, stage, module=MODULE):
    actor = users.get(request.user.pk)
    if not _eligible(actor, org_id, stage, module):
        raise PermissionDenied('Live approval authority is required.')
    auth = request.auth if isinstance(request.auth, dict) else {}
    if not auth.get('sid') or not AuthSession.objects.filter(
        pk=auth['sid'], user=actor, revoked_at__isnull=True,
        expires_at__gt=timezone.now(), mfa_verified_at__isnull=False,
    ).exists():
        raise PermissionDenied('A live authenticator session is required.')
    return actor


def _users(*ids):
    return {u.pk: u for u in User.objects.select_for_update().filter(pk__in=[i for i in ids if i]).order_by('pk')}


def _scope(request, module=MODULE, actions=(ACTION, STATUS_ACTION)):
    return Approval.objects.filter(organization_id=request.user.organization_id, module=module, action__in=actions)


def _output(row):
    return {key: getattr(row, key) for key in (
        'id', 'module', 'action', 'payload', 'maker_id', 'maker_reason', 'reviewer_id', 'review_note',
        'reviewed_at', 'approver_id', 'approval_note', 'decided_at', 'status', 'result_id', 'created_at', 'expires_at')}


def _audit(row, actor, note, action='UPDATE'):
    create_audit_log(row.organization, actor, action, 'BusinessApprovalRequest', row.pk, note)


def _validate_payload(payload, org_id):
    serializer = CategoryProposal(data=payload)
    serializer.is_valid(raise_exception=True)
    data = dict(serializer.validated_data)
    if Category.objects.filter(organization_id=org_id, name__iexact=data['name']).exists():
        raise ApprovalConflict('A category with this name already exists.')
    return data


def _status_category(payload, org_id):
    category = Category.objects.select_for_update().filter(
        organization_id=org_id, pk=payload['category_id']).first()
    if category is None:
        raise ApprovalConflict('Category is no longer available in this organization.')
    return category


def _status_snapshot(payload, org_id):
    category = _status_category(payload, org_id)
    if category.is_active != payload['expected_active']:
        raise ApprovalConflict('Category status changed. Refresh and submit a new proposal.')
    if category.is_active == payload['active']:
        raise ValidationError('Requested status must differ from current status.')
    return {**payload, 'name': category.name, 'expected_updated_at': category.updated_at.isoformat()}


def _validate_status_snapshot(payload, org_id):
    category = _status_category(payload, org_id)
    if (category.is_active != payload['expected_active'] or category.is_active == payload['active']
            or category.name != payload['name'] or category.updated_at.isoformat() != payload['expected_updated_at']):
        raise ApprovalConflict('Category changed since submission. A new proposal is required.')
    return category


def _receipt_response(receipt):
    # Return current committed state, not an old authorization or an OTP grant.
    return Response(_output(receipt.approval), status=receipt.response_status,
                    headers={'Idempotency-Replayed': 'true'})


def _replay(request, stage, identity, module=MODULE):
    if identity is None:
        return None
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=request.user.organization_id)
        actor = _live_actor(request, _users(request.user.pk), org.pk, stage, module)
        receipt = find_receipt(org.pk, actor.pk, identity)
        if receipt:
            return _receipt_response(receipt)
    return None


class CategoryApprovalCapabilitiesView(APIView):
    """Expose server-owned policy and effective stage, including read-only staff."""
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = MODULE
    policy_setting = "CATEGORY_CREATE_APPROVAL_REQUIRED"

    def get(self, request):
        enabled = getattr(settings, self.policy_setting)
        return Response({'enabled': enabled, 'stage': _stage(request.user, self.crm_page_permission) if enabled else None})


class CategoryApprovalView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = MODULE
    policy_setting = 'CATEGORY_CREATE_APPROVAL_REQUIRED'
    actions = (ACTION, STATUS_ACTION)
    submit_serializer = SubmitProposal
    label = 'category'

    def stage(self, request):
        return _stage(request.user, self.crm_page_permission)

    def scope(self, request):
        return _scope(request, self.crm_page_permission, self.actions)

    def prepare_payload(self, action, submitted, org_id):
        return _validate_payload(submitted, org_id) if action == ACTION else _status_snapshot(submitted, org_id)

    def check_duplicate(self, candidates, action, payload):
        if action == ACTION and candidates.filter(action=ACTION, payload__name__iexact=payload['name']).exists():
            raise ApprovalConflict('A live proposal already exists for this category name.')
        if action == STATUS_ACTION and candidates.filter(action=STATUS_ACTION, payload__category_id=payload['category_id']).exists():
            raise ApprovalConflict('A live status proposal already exists for this category.')

    def validate_execution(self, row, org_id):
        return _validate_payload(row.payload, org_id) if row.action == ACTION else _validate_status_snapshot(row.payload, org_id)

    def check_decision_budget(self, row, org_id, stage, validated):
        pass

    def apply_operation(self, row, org, actor, validated):
        if row.action == ACTION:
            try:
                with transaction.atomic():
                    category = Category.objects.create(organization=org, name=validated['name'], icon_key=validated['iconKey'], is_active=validated['active'])
            except IntegrityError:
                raise ApprovalConflict('Category creation conflicts with existing data.') from None
            create_audit_log(org, actor, 'CREATE', 'Category', category.pk, f'Created through approval request #{row.pk}.')
        else:
            category = validated
            before = category.is_active
            category.is_active = row.payload['active']
            category.save(update_fields=['is_active', 'updated_at'])
            create_audit_log(org, actor, 'UPDATE', 'Category', category.pk,
                f'Status changed {before} -> {category.is_active} through approval request #{row.pk}.')
        return category.pk

    def handle_exception(self, exc):
        if isinstance(exc, OperationalError) and is_sqlite_write_contention(exc):
            return Response({'detail': 'Database is busy. Refresh the queue and retry the same request.',
                             'code': 'write_contention'}, status=409)
        return super().handle_exception(exc)

    def initial(self, request, *args, **kwargs):
        if not getattr(settings, self.policy_setting):
            raise NotFound()
        super().initial(request, *args, **kwargs)
        if not self.stage(request):
            raise PermissionDenied(f'{self.label.capitalize()} approval authority is required.')

    def get(self, request):
        stage = self.stage(request)
        rows = self.scope(request)
        if stage == 'MAKER':
            rows = rows.filter(maker=request.user)
        elif stage == 'REVIEWER':
            rows = rows.filter(status=Approval.Status.PENDING_REVIEW, expires_at__gt=timezone.now()).exclude(maker=request.user)
        elif stage == 'APPROVER':
            rows = rows.filter(status=Approval.Status.PENDING_APPROVAL, reviewer__isnull=False, expires_at__gt=timezone.now()).exclude(maker=request.user).exclude(reviewer=request.user)
        else:
            raise PermissionDenied()
        paginator = PageNumberPagination()
        paginator.page_size = getattr(self, "approval_page_size", 25)
        page = paginator.paginate_queryset(rows.order_by('-created_at', '-pk'), request, view=self)
        return paginator.get_paginated_response([_output(row) for row in page])

    def post(self, request):
        if self.stage(request) != 'MAKER':
            raise PermissionDenied('Only a Maker may submit a proposal.')
        serializer = self.submit_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        identity = request_identity(request, f'{self.crm_page_permission}:MAKER:submit', serializer.validated_data)
        replay = _replay(request, 'MAKER', identity, self.crm_page_permission)
        if replay is not None:
            return replay
        denied = require_action_mfa(request, f'{self.label}-proposal-submit', force=True)
        if denied is not None:
            return denied
        with transaction.atomic():
            org = Organization.objects.select_for_update().get(pk=request.user.organization_id)
            actor = _live_actor(request, _users(request.user.pk), org.pk, 'MAKER', self.crm_page_permission)
            receipt = find_receipt(org.pk, actor.pk, identity)
            if receipt:
                return _receipt_response(receipt)
            action = serializer.validated_data['action']
            submitted = serializer.validated_data['payload']
            if self.crm_page_permission == 'products' and action == 'BULK_CREATE':
                reserve_bulk_units(request, len(submitted['products']), actor=actor)
            payload = self.prepare_payload(action, submitted, org.pk)
            now = timezone.now()
            # Serialized by the tenant lock; case-insensitive duplicate pending names.
            candidates = self.scope(request).filter(status__in=[Approval.Status.PENDING_REVIEW, Approval.Status.PENDING_APPROVAL], expires_at__gt=now)
            self.check_duplicate(candidates, action, payload)
            row = Approval.objects.create(organization=org, module=self.crm_page_permission, action=action,
                payload=payload, maker=actor, maker_reason=serializer.validated_data['reason'], expires_at=now + timedelta(hours=24))
            _audit(row, actor, f'Maker submitted {self.label} {action} proposal.', 'CREATE')
            record_receipt(org.pk, actor.pk, identity, row, 201)
        return Response(_output(row), status=201)


class ApprovalDecisionMixin:
    decision_serializer = Decision
    def get(self, request, pk):
        raise NotFound()

    def post(self, request, pk):
        stage = self.stage(request)
        if stage not in ('REVIEWER', 'APPROVER'):
            raise PermissionDenied('Only a Reviewer or Approver may decide.')
        serializer = self.decision_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        decision, note = serializer.validated_data['decision'], serializer.validated_data['note']
        if decision not in ({'verify', 'reject'} if stage == 'REVIEWER' else {'approve', 'reject'}):
            raise ValidationError('Decision is not available for this stage.')
        identity = request_identity(request, f'{self.crm_page_permission}:{stage}:decision:{pk}', serializer.validated_data)
        replay = _replay(request, stage, identity, self.crm_page_permission)
        if replay is not None:
            return replay
        # Avoid disclosing other tenant IDs or unverified proposals to approvers.
        expected = Approval.Status.PENDING_REVIEW if stage == 'REVIEWER' else Approval.Status.PENDING_APPROVAL
        if not self.scope(request).filter(pk=pk, status=expected).exists():
            raise NotFound()
        denied = require_action_mfa(request, f'{self.label}-proposal-decision', force=True)
        if denied is not None:
            return denied
        with transaction.atomic():
            org = Organization.objects.select_for_update().get(pk=request.user.organization_id)
            # Check a previously committed identical operation before testing the old stage.
            receipt = find_receipt(org.pk, request.user.pk, identity)
            if receipt:
                _live_actor(request, _users(request.user.pk), org.pk, stage, self.crm_page_permission)
                return _receipt_response(receipt)
            row = self.scope(request).select_for_update().filter(pk=pk).first()
            if not row or row.status != expected or row.expires_at <= timezone.now():
                raise ApprovalConflict()
            users = _users(request.user.pk, row.maker_id, row.reviewer_id)
            actor = _live_actor(request, users, org.pk, stage, self.crm_page_permission)
            if actor.pk in (row.maker_id, row.reviewer_id):
                raise PermissionDenied('Each stage requires a different person.')
            now = timezone.now()
            if decision != 'reject':
                if not _eligible(users.get(row.maker_id), org.pk, 'MAKER', self.crm_page_permission):
                    raise ApprovalConflict('Maker authority is no longer valid.')
                if stage == 'APPROVER' and not _eligible(users.get(row.reviewer_id), org.pk, 'REVIEWER', self.crm_page_permission):
                    raise ApprovalConflict('Reviewer authority is no longer valid.')
                validated = self.validate_execution(row, org.pk)
                self.check_decision_budget(row, org.pk, stage, validated)
                if row.module == 'products' and row.action == 'BULK_CREATE':
                    # Count the persisted and revalidated batch, never client-supplied size.
                    reserve_bulk_units(request, len(validated), actor=actor)
                reserve_critical_execution(actor, row.module, row.action, stage, decision)
            if stage == 'REVIEWER':
                row.reviewer, row.review_note, row.reviewed_at = actor, note, now
                row.status = Approval.Status.REJECTED if decision == 'reject' else Approval.Status.PENDING_APPROVAL
                if decision == 'reject':
                    row.decided_at = now
            else:
                row.approver, row.approval_note, row.decided_at = actor, note, now
                if decision == 'reject':
                    row.status = Approval.Status.REJECTED
                else:
                    row.result_id = self.apply_operation(row, org, actor, validated)
                    row.status = Approval.Status.APPLIED
                    transaction.on_commit(lambda: invalidate_storefront_cache(org.pk), robust=True)
            row.save()
            _audit(row, actor, f'{stage} decision: {decision}.')
            record_receipt(org.pk, actor.pk, identity, row, 200)
        return Response(_output(row))


class CategoryApprovalDecisionView(ApprovalDecisionMixin, CategoryApprovalView):
    pass
