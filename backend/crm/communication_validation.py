"""Strict communication input boundaries. Content remains plain text, not SQL or HTML."""
import re
import unicodedata
from collections.abc import Mapping
from rest_framework.exceptions import ValidationError
from accounts.approval_authorities import has_approval_authority

CHANNELS = ('In-app', 'Email', 'SMS')
CATEGORIES = ('Transactional', 'Support', 'Marketing', 'General')
TYPES = ('general', 'order', 'support', 'offer')
LINKS = ('', '/', '/products', '/orders', '/support')
TEMPLATE_FIELDS = frozenset(('name', 'channel', 'subject', 'body', 'category', 'status'))
DISPATCH_FIELDS = frozenset(('channel', 'subject', 'body', 'audience', 'scheduledAt', 'templateId', 'type', 'link'))


def require_fields(data, allowed):
    if not isinstance(data, Mapping) or set(data) - allowed:
        raise ValidationError({'detail': 'Unexpected communication fields.'})


def plain_text(value, field, minimum, maximum, multiline=False):
    if not isinstance(value, str):
        raise ValidationError({field: 'Enter text.'})
    value = value.strip()
    if not minimum <= len(value) <= maximum or not any(c.isalnum() for c in value):
        raise ValidationError({field: f'Enter meaningful text ({minimum}–{maximum} characters).'})
    if any(c in '<>' or (unicodedata.category(c).startswith('C') and not (multiline and c in '\n\r\t')) for c in value):
        raise ValidationError({field: 'Use plain text without markup or hidden control characters.'})
    if not multiline and any(c in '\r\n\t' for c in value):
        raise ValidationError({field: 'Use a single line of text.'})
    return value


def choice(value, field, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValidationError({field: 'Choose an available option.'})
    return value


def positive_id(value, field):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,17}', value):
        raise ValidationError({field: 'Choose a valid record.'})
    return int(value)


def audience_id(value):
    if value == 'all':
        return None
    if not isinstance(value, str) or not value.startswith('segment:'):
        raise ValidationError({'audience': 'Choose all customers or a valid segment.'})
    return positive_id(value[8:], 'audience')


def maker_allowed(user):
    return has_approval_authority(user, organization_id=user.organization_id, module='communications', stage='MAKER')


def validate_search(params):
    search = params.get('search', '')
    if len(search) > 160 or any(unicodedata.category(c).startswith('C') for c in search):
        raise ValidationError({'search': 'Use up to 160 characters without control characters.'})
    return search.strip()
