"""Server-side demo boundaries. No client-supplied organization or scope marker."""
from django.conf import settings
from .checkout_service import CheckoutConflict


def active():
    return getattr(settings, 'RAZORPAY_DEMO_ENABLED', False)


def organization_allowed(org_id):
    return not active() or org_id == settings.RAZORPAY_DEMO_ORGANIZATION_ID


def customer_allowed(user):
    return not active() or (user.organization_id == settings.RAZORPAY_DEMO_ORGANIZATION_ID
                            and user.pk in settings.RAZORPAY_DEMO_CUSTOMER_IDS)


def checkout_allowed(user):
    return not active() or (settings.RAZORPAY_DEMO_ACCEPT_NEW_ORDERS and customer_allowed(user))


def order_allowed(order):
    return not active() or (organization_allowed(order.organization_id)
                            and isinstance(order.crm_data, dict)
                            and order.crm_data.get('paymentDemoScope') == settings.RAZORPAY_DEMO_ORGANIZATION_ID)


def require_allocation(record):
    if active() and (not organization_allowed(record.organization_id) or not order_allowed(record.order)):
        raise CheckoutConflict('Payment is outside the authorized demo scope.')


def allocations(queryset, prefix=''):
    if active():
        queryset = queryset.filter(**{prefix + 'organization_id': settings.RAZORPAY_DEMO_ORGANIZATION_ID,
                                      prefix + 'order__crm_data__paymentDemoScope': settings.RAZORPAY_DEMO_ORGANIZATION_ID})
    return queryset
