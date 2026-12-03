"""Explicit module grants. Implemented workflows support cross-department assignment."""
from django.core.exceptions import ValidationError

STAGES = ('MAKER', 'REVIEWER', 'APPROVER')
ORDINARY_ROLES = frozenset(('SALES', 'MARKETING', 'SUPPORT', 'OPERATIONS', 'MANAGEMENT', 'ANALYST', 'FINANCE'))
CROSS_DEPARTMENT_MODULES = frozenset(('categories', 'products', 'inventory', 'coupons', 'orders', 'shipments', 'returns', 'support', 'productReviews', 'campaigns', 'banners', 'homepagePromotions', 'segments', 'leads', 'storefrontSettings', 'communications'))
MODULE_ROLES = {
    'categories': ('OPERATIONS',),
    'products': ('OPERATIONS',),
    'inventory': ('OPERATIONS',),
    'support': ('SUPPORT',),
    'productReviews': ('SUPPORT',),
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
    'storefrontSettings': ('MARKETING',),
}


def eligible_module(role, module):
    return role in ORDINARY_ROLES and module in MODULE_ROLES and (
        role in MODULE_ROLES[module] or module in CROSS_DEPARTMENT_MODULES)


def is_cross_department(role, module):
    return eligible_module(role, module) and role not in MODULE_ROLES[module]


def effective_authorities(user, *, permissions=None):
    """Fail closed for malformed/stale grants and privileged or inactive accounts."""
    pages = user.crm_permissions if permissions is None else permissions
    grants = user.approval_authorities
    if (not user.is_active or user.is_superuser or user.is_staff or not user.organization_id
            or user.security_locked_at or user.security_recovery_approver
            or not isinstance(pages, list) or not isinstance(grants, dict)):
        return {}
    return {module: stage for module, stage in grants.items()
            if module in pages and eligible_module(user.role, module) and stage in STAGES}


def validate_authorities(user, grants, pages):
    if not isinstance(grants, dict) or len(grants) > len(MODULE_ROLES):
        raise ValidationError('Provide a module-to-authority object.')
    if not user.is_active or user.is_staff or user.is_superuser or not user.organization_id or user.security_locked_at or user.security_recovery_approver or user.role not in ORDINARY_ROLES:
        if grants:
            raise ValidationError('Only active ordinary organization staff may receive approval authority.')
    for module, stage in grants.items():
        if not eligible_module(user.role, module):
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
