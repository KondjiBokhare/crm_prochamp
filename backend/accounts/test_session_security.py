from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from datetime import timedelta
from .models import User, AuthSession
from .token_service import create_access_token, create_refresh_token, decode_token
from .views import persist_refresh_token


@override_settings(ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=False)
class SessionSecurityTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email='sessions@example.com', password='StrongTest@123', role='SALES')

    def login(self):
        result = self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'StrongTest@123'}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        return result.data

    def me(self, access):
        return self.client.get('/api/auth/me/', HTTP_AUTHORIZATION=f'Bearer {access}').status_code

    def rotate(self, refresh):
        return self.client.post('/api/auth/refresh/', {'refresh': refresh}, format='json')

    def logout(self, refresh):
        return self.client.post('/api/auth/logout/', {'refresh': refresh}, format='json')

    def test_logout_revokes_access_and_refresh_immediately(self):
        pair = self.login()
        self.assertEqual(self.me(pair['access']), 200)
        self.assertEqual(self.logout(pair['refresh']).status_code, 200)
        self.assertEqual(self.me(pair['access']), 401)
        self.assertEqual(self.rotate(pair['refresh']).status_code, 401)

    def test_rotation_preserves_session_and_logout_revokes_both_access_tokens(self):
        pair = self.login()
        response = self.rotate(pair['refresh'])
        self.assertEqual(response.status_code, 200, response.data)
        new = response.data
        self.assertEqual(decode_token(pair['access'])['sid'], decode_token(new['access'])['sid'])
        self.assertEqual(self.me(pair['access']), 200)
        self.assertEqual(self.me(new['access']), 200)
        self.assertEqual(self.logout(pair['refresh']).status_code, 200)
        self.assertEqual(self.me(pair['access']), 401)
        self.assertEqual(self.me(new['access']), 401)
        self.assertEqual(self.rotate(new['refresh']).status_code, 401)

    def test_logout_does_not_revoke_other_device_session(self):
        first, second = self.login(), self.login()
        self.assertEqual(self.logout(first['refresh']).status_code, 200)
        self.assertEqual(self.me(first['access']), 401)
        self.assertEqual(self.me(second['access']), 200)

    def test_legacy_unbound_tokens_rejected(self):
        access, refresh = create_access_token(self.user), create_refresh_token(self.user)
        persist_refresh_token(self.user, refresh)
        self.assertEqual(self.me(access), 401)
        self.assertEqual(self.rotate(refresh).status_code, 401)

    def test_server_expiration_is_enforced(self):
        pair = self.login()
        AuthSession.objects.filter(user=self.user).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.me(pair['access']), 401)
        self.assertEqual(self.rotate(pair['refresh']).status_code, 401)

    def test_refresh_cannot_extend_absolute_expiration(self):
        pair = self.login()
        result = self.rotate(pair['refresh'])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(decode_token(pair['refresh'], 'refresh')['exp'], decode_token(result.data['refresh'], 'refresh')['exp'])

    def test_refresh_reuse_revokes_entire_family_but_not_other_session(self):
        first, other = self.login(), self.login()
        rotated = self.rotate(first['refresh'])
        self.assertEqual(rotated.status_code, 200)
        second = rotated.data
        self.assertEqual(self.rotate(first['refresh']).status_code, 401)
        self.assertEqual(self.me(first['access']), 401)
        self.assertEqual(self.me(second['access']), 401)
        self.assertEqual(self.rotate(second['refresh']).status_code, 401)
        self.assertEqual(self.me(other['access']), 200)

    def test_staff_access_lifetime_is_ten_minutes(self):
        payload = decode_token(self.login()['access'])
        self.assertEqual(payload['exp'] - payload['iat'], 600)
