from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.throttling import ScopedRateThrottle
from .mfa_service import complete_login_challenge


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])
def verify_mfa_login(request):
    if request.data.get('recovery_email') is True:
        from .account_recovery import verify_recovery_email
        return verify_recovery_email(request.data.get('challenge'), request.data.get('code'))
    return complete_login_challenge(request.data.get('challenge'), request.data.get('code'), request,
                                    recovery=request.data.get('recovery') is True,
                                    regenerate=request.data.get('regenerate') is True,
                                    assisted=request.data.get('assisted') is True)


verify_mfa_login.cls.throttle_scope = 'auth-login'
