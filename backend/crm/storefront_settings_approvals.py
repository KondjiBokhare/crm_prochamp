"""Independent publication of public-store settings. No direct API writes."""
import base64
import binascii
import io
import json
import re

from django.conf import settings
from PIL import Image, UnidentifiedImageError
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import HasCRMPagePermission
from .business_approvals import (ApprovalConflict, ApprovalDecisionMixin,
    CategoryApprovalView, StrictSerializer, _stage, _output)
from .models import CrmSettings, BusinessApprovalRequest
from .promotion_approvals import digest, safe_urls
from .services import create_audit_log

MODULE = 'storefrontSettings'
POLICY = 'STOREFRONT_SETTINGS_APPROVAL_REQUIRED'
UPDATE = 'PUBLISH_STOREFRONT_SETTINGS'
MAX_SETTINGS_BYTES = 256 * 1024
FOOTER_PATHS = frozenset(('/about', '/contact', '/faq', '/shipping', '/returns', '/privacy', '/terms'))
PURPOSE_ICONS = frozenset(('gamepad', 'briefcase', 'video', 'education', 'tv', 'package'))
BENEFIT_ICONS = frozenset(('shield', 'truck', 'credit-card', 'return', 'support', 'package'))


def invalid(path, reason):
    raise serializers.ValidationError({path: reason})


def obj(value, fields, path):
    if not isinstance(value, dict) or set(value) != set(fields):
        invalid(path, 'Expected exactly the supported fields.')
    return value


def text(value, limit, path, required=False):
    if (not isinstance(value, str) or len(value) > limit or (required and not value.strip())
            or any((ord(c) < 32 and c not in '\n\r\t') or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        invalid(path, f'Expected text up to {limit} characters.')


def texts(value, fields, path):
    obj(value, fields, path)
    for key, limit in fields.items():
        text(value[key], limit, f'{path}.{key}', required=key == 'name')


def logo(value):
    if value == '':
        return
    if not isinstance(value, str) or len(value) > 165000:
        invalid('brand.logoImage', 'Upload a compressed raster logo (max 120 KB).')
    match = re.fullmatch(r'data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/]+={0,2})', value)
    if not match:
        invalid('brand.logoImage', 'Only embedded JPEG, PNG and WebP logos are allowed.')
    try:
        raw = base64.b64decode(match[2], validate=True)
        if len(raw) > 120 * 1024:
            raise ValueError('Oversized logo')
        with Image.open(io.BytesIO(raw)) as image:
            if (image.format != match[1].upper() or max(image.size) > 1200
                    or getattr(image, 'n_frames', 1) != 1):
                raise ValueError('Invalid format or dimensions')
            image.verify()
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
    except (ValueError, OSError, SyntaxError, binascii.Error, UnidentifiedImageError, Image.DecompressionBombError):
        invalid('brand.logoImage', 'Invalid raster image or dimensions (maximum 1200 pixels).')


def rows(value, path, fields, icons=None):
    if not isinstance(value, list) or len(value) > 20:
        invalid(path, 'At most 20 rows are allowed.')
    seen = set()
    for row in value:
        texts(row, fields, path)
        key = row.get('id', row.get('path'))
        if not key or key in seen:
            invalid(path, 'Unique nonempty identifiers are required.')
        seen.add(key)
        if icons is not None and row['icon'] not in icons:
            invalid(path, 'Choose a supported icon.')
        if path == 'footer.links' and row['path'] not in FOOTER_PATHS:
            invalid(path, 'Only standard storefront footer routes are allowed.')


def validate_settings(data):
    obj(data, ('brand', 'topBar', 'contact', 'footer', 'homepage'), 'settings')
    if len(json.dumps(data, ensure_ascii=True).encode()) > MAX_SETTINGS_BYTES:
        invalid('settings', 'Settings exceed the 256 KB publication limit.')
    brand = obj(data['brand'], ('name', 'tagline', 'logoMark', 'logoImage'), 'brand')
    texts({k: brand[k] for k in ('name', 'tagline', 'logoMark')}, {'name':70,'tagline':160,'logoMark':160}, 'brand')
    logo(brand['logoImage'])
    texts(data['topBar'], {'message':160,'helpLabel':160,'trackLabel':160}, 'topBar')
    texts(data['contact'], {'email':180,'phone':80,'address':1000,'hours':200}, 'contact')
    if data['contact']['email']:
        serializers.EmailField(max_length=180).run_validation(data['contact']['email'])
    footer = obj(data['footer'], ('description','links'), 'footer')
    text(footer['description'], 1000, 'footer.description')
    rows(footer['links'], 'footer.links', {'label':60,'path':40})
    homepage = obj(data['homepage'], ('sections','purposes','benefits','heroBenefits'), 'homepage')
    sections = obj(homepage['sections'], ('hero','promos','bestSelling','deals','buildPc','purposes','brands','benefits'), 'homepage.sections')
    for key, section in sections.items():
        fields = {} if key in ('hero','promos') else {'title':160,'subtitle':300}
        if key == 'buildPc':
            fields = {'eyebrow':160,'titleFirst':160,'titleHighlight':160,'description':1000,'buttonText':100,'buttonUrl':500}
        obj(section, ('enabled', *fields), f'homepage.sections.{key}')
        if type(section['enabled']) is not bool:
            invalid(f'homepage.sections.{key}.enabled', 'Expected a boolean.')
        texts({k: section[k] for k in fields}, fields, f'homepage.sections.{key}')
        if key == 'buildPc':
            safe_urls(section['buttonUrl'], '')
    rows(homepage['purposes'], 'homepage.purposes', {'id':100,'title':160,'description':500,'category':100,'icon':32}, PURPOSE_ICONS)
    rows(homepage['benefits'], 'homepage.benefits', {'id':100,'title':160,'description':500,'icon':32}, BENEFIT_ICONS)
    benefits = homepage['heroBenefits']
    if not isinstance(benefits, list) or len(benefits) > 8:
        invalid('homepage.heroBenefits', 'At most eight labels are allowed.')
    for value in benefits:
        text(value, 160, 'homepage.heroBenefits', required=True)
    return data


def current(org_id, lock=False):
    rows = CrmSettings.objects.filter(organization_id=org_id)
    if lock:
        rows = rows.select_for_update()
    record = rows.first()
    data = record.data if record else {}
    if not isinstance(data, dict):
        raise ApprovalConflict('Existing settings require migration before publication.')
    return record, data, digest({'data': data, 'updated_at': record.updated_at.isoformat() if record else None})


class Target(StrictSerializer):
    expected_fingerprint = serializers.RegexField(r'\A[0-9a-f]{64}\Z')
    details = serializers.DictField()

    def validate_details(self, value):
        return validate_settings(value)


class Submit(StrictSerializer):
    action = serializers.ChoiceField(choices=(UPDATE,))
    payload = Target()
    reason = serializers.CharField(min_length=10, max_length=500)


class StorefrontSettingsSnapshot(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = MODULE

    def get(self, request):
        _, data, fingerprint = current(request.user.organization_id)
        enabled = bool(getattr(settings, POLICY, False))
        return Response({'enabled': enabled, 'stage': _stage(request.user, MODULE) if enabled else None,
                         'settings': data, 'fingerprint': fingerprint}, headers={'Cache-Control': 'private, no-store'})


class StorefrontSettingsApproval(CategoryApprovalView):
    crm_page_permission = MODULE
    policy_setting = POLICY
    actions = (UPDATE,)
    submit_serializer = Submit
    label = 'storefront-settings'
    approval_page_size = 5

    def get(self, request):
        response = super().get(request)
        response['Cache-Control'] = 'private, no-store'
        return response

    def prepare_payload(self, action, submitted, org_id):
        serializer = Target(data=submitted)
        serializer.is_valid(raise_exception=True)
        value = serializer.validated_data
        _, before, fingerprint = current(org_id, lock=True)
        if fingerprint != value['expected_fingerprint']:
            raise ApprovalConflict('Published settings changed. Refresh and prepare a new proposal.')
        if len(json.dumps(before, ensure_ascii=True).encode()) > MAX_SETTINGS_BYTES:
            raise ApprovalConflict('Legacy settings exceed the history size limit; migrate them first.')
        if before == value['details']:
            raise ApprovalConflict('No settings changes were submitted.')
        return {'expected_fingerprint': fingerprint, 'before': before, 'details': value['details']}

    def check_duplicate(self, candidates, action, payload):
        if candidates.exists():
            raise ApprovalConflict('A storefront settings proposal is already awaiting a decision.')

    def validate_execution(self, row, org_id):
        record, before, fingerprint = current(org_id, lock=True)
        if fingerprint != row.payload['expected_fingerprint'] or before != row.payload['before']:
            raise ApprovalConflict('Published settings changed. Submit a new proposal.')
        return record, validate_settings(row.payload['details'])

    def apply_operation(self, row, org, actor, validated):
        record, data = validated
        if record is None:
            record = CrmSettings(organization=org)
        record.data, record.updated_by = data, actor
        record.save()
        create_audit_log(org, actor, 'UPDATE', 'CrmSettings', record.pk,
                         f'Published through approval request #{row.pk}.')
        # Shared approval engine invalidates storefront cache after commit.
        return record.pk


class StorefrontSettingsDecision(ApprovalDecisionMixin, StorefrontSettingsApproval):
    pass


class StorefrontSettingsHistory(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = MODULE

    def get(self, request):
        rows = BusinessApprovalRequest.objects.filter(organization_id=request.user.organization_id,
            module=MODULE, action=UPDATE, status=BusinessApprovalRequest.Status.APPLIED).order_by('-decided_at', '-pk')
        pager = PageNumberPagination()
        pager.page_size = 5
        page = pager.paginate_queryset(rows, request, view=self)
        response = pager.get_paginated_response([_output(row) for row in page])
        response['Cache-Control'] = 'private, no-store'
        return response
