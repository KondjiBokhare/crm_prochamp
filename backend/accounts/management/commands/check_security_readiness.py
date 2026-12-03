"""Deployment checks; managed mode uses isolated, expiring probe keys."""
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from redis.exceptions import RedisError

from accounts.action_quotas import RESERVE_SCRIPT, redis_client
from accounts.managed_quota_readiness import managed_store_findings, probe_managed_quota
from accounts.security_readiness import quota_store_findings


class Command(BaseCommand):
    help = 'Verify dedicated security quota Redis and review production security settings.'

    def add_arguments(self, parser):
        parser.add_argument('--upstash-test', action='store_true', help='Local isolated probe using UPSTASH_TEST_URL; does not switch application quotas.')
        parser.add_argument('--production', action='store_true', help='Require production authentication and transport settings.')

    def handle(self, *args, **options):
        blockers, advisories = [], []
        quota_url = settings.ACTION_QUOTA_REDIS_URL
        provider = settings.ACTION_QUOTA_REDIS_PROVIDER
        if options['upstash_test']:
            if options['production'] or not settings.DEBUG:
                raise CommandError('--upstash-test is restricted to local debug settings.')
            quota_url = os.environ.get('UPSTASH_TEST_URL', '')
            provider = 'upstash'
        if provider not in {'redis', 'upstash'}:
            raise CommandError('Unsupported security quota Redis provider.')
        cache_config = settings.CACHES['default']
        cache_url = cache_config.get('LOCATION')
        if not settings.ACTION_QUOTA_ENABLED or not settings.PLATFORM_LOGIN_LIMIT_ENABLED:
            blockers.append('Security quota or platform login limits are disabled.')
        if not quota_url:
            blockers.append('ACTION_QUOTA_REDIS_URL must be configured.')
        else:
            try:
                if provider == 'upstash':
                    errors, _ = managed_store_findings(quota_url, cache_url, None, None)
                    if errors:
                        raise CommandError(' '.join(errors))
                quota = redis_client(quota_url)
                if quota.ping() is not True:
                    raise ValueError('Quota PING failed')
                quota_info = quota.info()
                cache = None
                cache_info = None
                if cache_config['BACKEND'] == 'django.core.cache.backends.redis.RedisCache':
                    if not isinstance(cache_url, str) or not cache_url:
                        blockers.append('Application Redis endpoint could not be verified.')
                    else:
                        cache = redis_client(cache_url)
                        if cache.ping() is not True:
                            raise ValueError('Cache PING failed')
                        cache_info = cache.info()
                else:
                    # Local memory cache has no Redis instance to compare.
                    if options['production']:
                        blockers.append('Production application cache must use Redis.')
                    cache_info = {'run_id': 'non-redis-cache'}
                if provider == 'upstash':
                    errors, warnings = managed_store_findings(quota_url, cache_url, quota_info, cache_info)
                    blockers.extend(errors)
                    advisories.extend(warnings)
                    if not blockers:
                        probe_managed_quota(quota, RESERVE_SCRIPT, cache=cache)
                        self.stdout.write('Managed Redis quota probe passed: reservation, denial, TTL, expiry and concurrent admission.')
                else:
                    errors, warnings = quota_store_findings(quota_info, cache_info or {})
                    blockers.extend(errors)
                    advisories.extend(warnings)
            except (RedisError, ValueError, TypeError, OSError):
                blockers.append('Redis connectivity, server metadata or isolated quota probe could not be verified.')
        if options['production']:
            if settings.DEBUG:
                blockers.append('DEBUG must be disabled.')
            if not settings.STAFF_TOTP_REQUIRED or not settings.ACTION_STEP_UP_REQUIRED:
                blockers.append('Staff MFA and sensitive-action step-up must be enabled.')
            if not settings.SESSION_COOKIE_SECURE or not settings.CSRF_COOKIE_SECURE:
                blockers.append('Secure session and CSRF cookies must be enabled.')
            key = settings.JWT_SIGNING_KEY
            if not isinstance(key, str) or len(key) < 32 or key == settings.SECRET_KEY:
                blockers.append('JWT signing requires a separate strong key.')
            try:
                from cryptography.fernet import Fernet
                Fernet(settings.MFA_ENCRYPTION_KEY.encode())
            except (ValueError, TypeError, AttributeError):
                blockers.append('MFA encryption key is missing or invalid.')
            if settings.ROOT_ADMIN_ENABLED or settings.PLATFORM_ADMIN_ENABLED:
                if settings.ADMIN_GATEWAY_MODE != 'private' or not settings.ADMIN_GATEWAY_SECRET or not settings.ADMIN_GATEWAY_HOST or not settings.ADMIN_GATEWAY_TRUSTED_PEERS:
                    blockers.append('Enabled administrative panels require a configured private gateway.')
            advisories.append('Verify HTTPS enforcement, HSTS, approval feature policies, browser security and gateway isolation on the deployed origin.')
        for item in advisories:
            self.stdout.write(self.style.WARNING(item))
        for item in blockers:
            self.stderr.write(self.style.ERROR(item))
        if blockers:
            raise CommandError('Security readiness checks failed. No application data or settings were modified; only isolated probe keys may have been touched.')
        self.stdout.write(self.style.SUCCESS('Configured readiness checks passed; this is not a complete security certification.'))
