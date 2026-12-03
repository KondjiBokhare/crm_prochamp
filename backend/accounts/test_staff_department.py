"""Department transfer and explicit cross-department authority regression tests."""
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from .approval_authorities import effective_authorities
from .mfa_service import cipher
from .models import AuthSession, MfaLoginChallenge, Organization, RefreshToken, StaffAccessChange, TotpDevice, User
from .permission_rollback import valid_snapshot
from .views import issue_session_tokens
from crm.models import AuditLog, BusinessApprovalRequest as Approval, DiscountCoupon


@override_settings(ACTION_STEP_UP_REQUIRED=False, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True,
                   COUPON_APPROVAL_REQUIRED=True, PRODUCT_CREATE_APPROVAL_REQUIRED=True, CATEGORY_CREATE_APPROVAL_REQUIRED=True)
class StaffDepartmentTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org=Organization.objects.create(name='Department tenant A')
        self.other=Organization.objects.create(name='Department tenant B')
        self.admin=User.objects.create_user(email='admin@example.com',role='ADMIN',organization=self.org,crm_permissions=['userManagement'])
        self.staff=User.objects.create_user(email='staff@example.com',role='OPERATIONS',organization=self.org,
            crm_permissions=['products'],approval_authorities={'products':'MAKER'},action_quota_limit=12)
        self.admin_client,self.secret=self.login(self.admin)
        self.url=f'/api/auth/staff/{self.staff.pk}/'
        self.transfer={'role':'MARKETING','expected_role':'OPERATIONS','role_change_reason':'Team transfer'}

    def login(self,user):
        seed=pyotp.random_base32()
        TotpDevice.objects.get_or_create(user=user,defaults={'encrypted_secret':cipher().encrypt(seed.encode()).decode(),'confirmed_at':timezone.now()})
        access,_=issue_session_tokens(user,mfa_verified=True)
        client=APIClient();client.credentials(HTTP_AUTHORIZATION='Bearer '+access)
        return client,seed

    def change(self,body=None,url=None,otp=True):
        headers={'HTTP_X_ACTION_OTP':pyotp.TOTP(self.secret).now()} if otp else {}
        return self.admin_client.patch(url or self.url,self.transfer if body is None else body,format='json',**headers)

    def pending(self, maker, reviewer=None, status='PENDING_REVIEW', org=None):
        return Approval.objects.create(organization=org or self.org,module='products',action='CREATE',payload={},maker=maker,
            maker_reason='Test proposal',reviewer=reviewer,status=status,expires_at=timezone.now()+timedelta(hours=1))

    def test_transfer_clears_access_preserves_quota_revokes_sessions_and_audits(self):
        first,refresh=issue_session_tokens(self.staff,mfa_verified=True)
        second,_=issue_session_tokens(self.staff,mfa_verified=True)
        MfaLoginChallenge.objects.create(user=self.staff,token_digest='a'*64,password_digest='b'*64,expires_at=timezone.now()+timedelta(minutes=5))
        self.assertEqual(self.change(otp=False).status_code,403)
        response=self.change();self.assertEqual(response.status_code,200,response.data)
        self.staff.refresh_from_db();self.assertEqual(self.staff.role,'MARKETING')
        self.assertEqual(self.staff.crm_permissions,[]);self.assertEqual(self.staff.approval_authorities,{})
        self.assertEqual(self.staff.action_quota_limit,12)
        self.assertFalse(AuthSession.objects.filter(user=self.staff,revoked_at__isnull=True).exists())
        self.assertFalse(RefreshToken.objects.filter(user=self.staff,revoked_at__isnull=True).exists())
        self.assertFalse(MfaLoginChallenge.objects.filter(user=self.staff).exists())
        for token in (first,second):
            self.assertEqual(APIClient().get('/api/auth/me/',HTTP_AUTHORIZATION='Bearer '+token).status_code,401)
        self.assertEqual(APIClient().post('/api/auth/refresh/',{'refresh':refresh},format='json').status_code,401)
        row=StaffAccessChange.objects.get(target=self.staff)
        self.assertEqual((row.before['role'],row.after['role']),('OPERATIONS','MARKETING'))
        self.assertFalse(valid_snapshot(self.staff,row.before))
        self.assertTrue(AuditLog.objects.filter(entity_type='User',entity_id=str(self.staff.pk),description__contains='Team transfer').exists())

    def test_transfer_invalidates_only_open_involved_proposals(self):
        other=User.objects.create_user(email='other@example.com',role='OPERATIONS',organization=self.org)
        made=self.pending(self.staff)
        reviewed=self.pending(other,self.staff,'PENDING_APPROVAL')
        applied=self.pending(self.staff,status='APPLIED')
        unrelated=self.pending(other)
        result=self.change();self.assertEqual(result.status_code,200,result.data)
        for row in (made,reviewed):
            row.refresh_from_db();self.assertEqual(row.status,'REJECTED');self.assertIsNone(row.approver_id);self.assertIn('department transfer',row.approval_note)
        applied.refresh_from_db();unrelated.refresh_from_db()
        self.assertEqual(applied.status,'APPLIED');self.assertEqual(unrelated.status,'PENDING_REVIEW')

    def test_bare_role_and_combined_permissions_are_rejected(self):
        for body in ({'role':'MARKETING'},{**self.transfer,'permissions':['coupons']},{**self.transfer,'approval_authorities':{'coupons':'MAKER'}}):
            self.assertEqual(self.change(body,otp=False).status_code,400)
        self.staff.refresh_from_db();self.assertEqual(self.staff.role,'OPERATIONS')

    def test_stale_department_rejected(self):
        response=self.change({**self.transfer,'expected_role':'SALES'})
        self.assertEqual(response.status_code,409,response.data)
        self.staff.refresh_from_db();self.assertEqual(self.staff.role,'OPERATIONS')

    def test_privileged_promotion_denied(self):
        response=self.change({**self.transfer,'role':'ADMIN'})
        self.assertEqual(response.status_code,400,response.data)
        self.staff.refresh_from_db();self.assertEqual(self.staff.role,'OPERATIONS')

    def test_cross_tenant_transfer_denied(self):
        foreign=User.objects.create_user(email='foreign@example.com',role='OPERATIONS',organization=self.other)
        self.assertEqual(self.change(url=f'/api/auth/staff/{foreign.pk}/').status_code,404)
        foreign.refresh_from_db();self.assertEqual(foreign.role,'OPERATIONS')

    def test_protected_recovery_approver_cannot_transfer(self):
        self.staff.security_recovery_approver=True;self.staff.save(update_fields=['security_recovery_approver'])
        self.assertFalse(self.admin_client.get(self.url).data['department_change_allowed'])
        self.assertEqual(self.change().status_code,403)

    def test_role_change_audit_failure_rolls_back_transfer_and_revocation(self):
        issue_session_tokens(self.staff,mfa_verified=True)
        with patch('accounts.views.record_tenant_management_audit',side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):self.change()
        self.staff.refresh_from_db();self.assertEqual(self.staff.role,'OPERATIONS')
        self.assertEqual(self.staff.approval_authorities,{'products':'MAKER'})
        self.assertTrue(AuthSession.objects.filter(user=self.staff,revoked_at__isnull=True).exists())
        self.assertFalse(StaffAccessChange.objects.exists())

    def test_cross_department_grant_requires_confirmation_and_fresh_mfa(self):
        body={'permissions':['products','coupons'],'approval_authorities':{'products':'MAKER','coupons':'MAKER'}}
        self.assertEqual(self.change(body,otp=False).status_code,400)
        self.assertEqual(self.change({**body,'cross_department_confirmed':True},otp=False).status_code,403)
        response=self.change({**body,'cross_department_confirmed':True})
        self.assertEqual(response.status_code,200,response.data)
        self.staff.refresh_from_db();self.assertEqual(self.staff.role,'OPERATIONS')
        self.assertEqual(effective_authorities(self.staff),body['approval_authorities'])
        self.assertTrue(AuditLog.objects.filter(description__contains='Cross-department assignments').exists())
        self.assertEqual(self.change({**body,'cross_department_confirmed':True}).status_code,403)

    def test_cross_department_grant_requires_page_and_supported_module(self):
        for grant in ({'coupons':'MAKER'},{'campaigns':'APPROVER'},{'userManagement':'MAKER'}):
            response=self.change({'approval_authorities':grant},otp=False)
            self.assertEqual(response.status_code,400,response.data)
        self.staff.refresh_from_db();self.assertEqual(self.staff.approval_authorities,{'products':'MAKER'})

    def test_page_access_without_authority_does_not_create_coupon(self):
        self.staff.crm_permissions=['coupons'];self.staff.approval_authorities={};self.staff.save()
        client,seed=self.login(self.staff)
        self.assertEqual(client.get('/api/crm/approvals/coupons/capabilities/').data['stage'],None)
        self.assertEqual(client.post('/api/crm/approvals/coupons/',{},format='json',HTTP_X_ACTION_OTP=pyotp.TOTP(seed).now()).status_code,403)
        self.assertFalse(DiscountCoupon.objects.exists())

    def test_operations_maker_marketing_reviewer_finance_approver(self):
        # Assign the Operations Maker through the real admin permission endpoint.
        response=self.change({'permissions':['coupons'],'approval_authorities':{'coupons':'MAKER'},'cross_department_confirmed':True})
        self.assertEqual(response.status_code,200,response.data)
        self.staff.refresh_from_db()
        reviewer=User.objects.create_user(email='reviewer@example.com',role='MARKETING',organization=self.org,crm_permissions=['coupons'],approval_authorities={'coupons':'REVIEWER'})
        finance=User.objects.create_user(email='finance@example.com',role='FINANCE',organization=self.org)
        # The next TOTP counter is accepted within the existing one-step window.
        counter=TotpDevice.objects.get(user=self.admin).last_counter
        code=pyotp.TOTP(self.secret).generate_otp(counter+1)
        granted=self.admin_client.patch(f'/api/auth/staff/{finance.pk}/',{'permissions':['coupons'],'approval_authorities':{'coupons':'APPROVER'},'cross_department_confirmed':True},format='json',HTTP_X_ACTION_OTP=code)
        self.assertEqual(granted.status_code,200,granted.data)
        finance.refresh_from_db()
        maker_client,maker_seed=self.login(self.staff);review_client,review_seed=self.login(reviewer);finance_client,finance_seed=self.login(finance)
        url='/api/crm/approvals/coupons/'
        payload={'code':'TECH10','name':'Test coupon','discount_type':'PERCENT','value':'10','min_order_value':'100','max_discount':'100','ends_at':(timezone.now()+timedelta(days=10)).isoformat(),'usage_limit':100,'is_active':True}
        response=maker_client.post(url,{'action':'CREATE','payload':payload,'reason':'Sale'},format='json',HTTP_X_ACTION_OTP=pyotp.TOTP(maker_seed).now())
        self.assertEqual(response.status_code,201,response.data);pk=response.data['id'];self.assertFalse(DiscountCoupon.objects.exists())
        decision=f'{url}{pk}/decision/'
        self.assertEqual(finance_client.get(url).data['count'],0)
        verified=review_client.post(decision,{'decision':'verify','note':'Checked'},format='json',HTTP_X_ACTION_OTP=pyotp.TOTP(review_seed).now())
        self.assertEqual(verified.status_code,200,verified.data);self.assertFalse(DiscountCoupon.objects.exists())
        final=finance_client.post(decision,{'decision':'approve','note':'Budget reviewed'},format='json',HTTP_X_ACTION_OTP=pyotp.TOTP(finance_seed).now())
        self.assertEqual(final.status_code,200,final.data);self.assertTrue(DiscountCoupon.objects.filter(code='TECH10',organization=self.org,is_active=True).exists())

    def test_explicit_storefront_settings_assignment_requires_cross_department_confirmation(self):
        body={'permissions':['storefrontSettings'],'approval_authorities':{'storefrontSettings':'MAKER'}}
        self.assertEqual(self.change(body,otp=False).status_code,400)
        response=self.change({**body,'cross_department_confirmed':True})
        self.assertEqual(response.status_code,200,response.data)
        self.staff.refresh_from_db()
        self.assertEqual(effective_authorities(self.staff),body['approval_authorities'])
