from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.throttling import ScopedRateThrottle
from .mfa_service import complete_login_challenge
from .browser_refresh import cookie_auth_endpoint


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])
@cookie_auth_endpoint("mfa")
def verify_mfa_login(request):
    from .customer_email_login import customer_challenge_exists, verify_customer_email_login
    if customer_challenge_exists(request.data.get('challenge')):
        return verify_customer_email_login(request)
    from .recovery_reset import begin_replacement, complete_replacement
    if request.data.get('replacement_start') is True:
        return begin_replacement(request.data.get('challenge'))
    if request.data.get('replacement_email') is True or request.data.get('replacement_totp') is True:
        return complete_replacement(request.data.get('challenge'), request.data.get('code'),
                                    email_stage=request.data.get('replacement_email') is True,
                                    new_password=request.data.get('new_password'))
    if request.data.get('recovery_email') is True:
        from .account_recovery import verify_recovery_email
        return verify_recovery_email(request.data.get('challenge'), request.data.get('code'))
    return complete_login_challenge(request.data.get('challenge'), request.data.get('code'), request,
                                    recovery=request.data.get('recovery') is True,
                                    regenerate=request.data.get('regenerate') is True,
                                    assisted=request.data.get('assisted') is True)


verify_mfa_login.cls.throttle_scope = 'auth-login'
