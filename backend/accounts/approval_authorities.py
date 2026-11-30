"""Department-scoped grants. Workflow execution must also check request stage and actor independence."""
from django.core.exceptions import ValidationError

STAGES = ('MAKER', 'REVIEWER', 'APPROVER')
MODULE_ROLES = {
    'categories': ('OPERATIONS',),
    'products': ('OPERATIONS',),
    'inventory': ('OPERATIONS',),
    'support': ('SUPPORT',),
    'orders': ('SUPPORT', 'OPERATIONS'),
    'returns': ('SUPPORT', 'OPERATIONS'),
    'shipments': ('OPERATIONS',),
    'customers': ('SUPPORT', 'SALES'),
    'leads': ('SALES',),
    'coupons': ('MARKETING',),
    'campaigns': ('MARKETING',),
    'banners': ('MARKETING',),
    'homepagePromotions': ('MARKETING',),
    'communications': ('MARKETING', 'SALES'),
    'segments': ('MARKETING', 'SALES'),
}


def effective_authorities(user, *, permissions=None):
    """Fail closed for malformed/stale grants and privileged or inactive accounts."""
    pages = user.crm_permissions if permissions is None else permissions
    grants = user.approval_authorities
    if (not user.is_active or user.is_superuser or user.is_staff or not user.organization_id
            or not isinstance(pages, list) or not isinstance(grants, dict)):
        return {}
    return {module: stage for module, stage in grants.items()
            if module in pages and user.role in MODULE_ROLES.get(module, ()) and stage in STAGES}


def validate_authorities(user, grants, pages):
    if not isinstance(grants, dict) or len(grants) > len(MODULE_ROLES):
        raise ValidationError('Provide a module-to-authority object.')
    if not user.is_active or user.is_staff or user.is_superuser or not user.organization_id:
        if grants:
            raise ValidationError('Only active ordinary organization staff may receive approval authority.')
    for module, stage in grants.items():
        if module not in MODULE_ROLES or user.role not in MODULE_ROLES[module]:
            raise ValidationError(f'Authority is unavailable for this department: {module}.')
        if module not in pages:
            raise ValidationError(f'Page access is required for {module}.')
        if stage not in STAGES:
            raise ValidationError('Choose MAKER, REVIEWER or APPROVER.')
    return dict(grants)


def has_approval_authority(user, *, organization_id, module, stage):
    return bool(getattr(user, 'is_authenticated', False) and organization_id
                and user.organization_id == organization_id and stage in STAGES
                and effective_authorities(user).get(module) == stage)
