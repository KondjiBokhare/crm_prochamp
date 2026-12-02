"""Read the signed-in employee's combined write quota; never accept a user ID."""
from django.conf import settings
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .action_quotas import is_quota_actor, quota_snapshot, QuotaUnavailable


class MyActionQuotaView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not is_quota_actor(request.user):
            raise PermissionDenied('Staff quota is available to staff accounts only.')
        if not settings.ACTION_QUOTA_ENABLED:
            raise QuotaUnavailable()
        result = quota_snapshot(request.user.pk, user_limit=request.user.action_quota_limit)
        emergency = quota_snapshot(request.user.pk, emergency=True)
        critical = quota_snapshot(request.user.pk, user_limit=request.user.action_quota_limit, critical=True)
        fields = ('limit', 'used', 'remaining', 'window_seconds')
        return Response({key: result[key] for key in fields} | {
            'emergency': {key: emergency[key] for key in fields},
            'critical': {key: critical[key] for key in fields},
        })
