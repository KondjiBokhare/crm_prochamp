import uuid
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.mfa_service import cipher
from accounts.models import Organization, TotpDevice, User
from accounts.views import issue_session_tokens
from .models import ApprovalActionReceipt, AuditLog, BusinessApprovalRequest as Approval, DiscountCoupon


@override_settings(COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class CouponApprovalTests(APITestCase):
    url = '/api/crm/approvals/coupons/'
    direct = '/api/crm/coupons/'

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Coupon A')
        self.other = Organization.objects.create(name='Coupon B')
        self.maker = self.actor('maker','MAKER')
        self.reviewer = self.actor('reviewer','REVIEWER')
        self.approver = self.actor('approver','APPROVER')

    def actor(self,name,stage,org=None,role='MARKETING'):
        user = User.objects.create_user(email=f'coupon-{name}@example.com', organization=org or self.org,
            role=role, crm_permissions=['coupons'], approval_authorities={'coupons':stage} if stage else {})
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(), encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token, _ = issue_session_tokens(user,mfa_verified=True)
        client = APIClient(); client.credentials(HTTP_AUTHORIZATION='Bearer '+token)
        return user,client,secret

    def terms(self,**changes):
        return dict(dict(name='Weekend offer',discount_type='PERCENT',value='10.00',min_order_value='2000.00',
                         max_discount='500.00',starts_at=None,ends_at=(timezone.now()+timedelta(days=10)).isoformat(),usage_limit=100),**changes)

    def payload(self,**changes):
        return dict(dict(self.terms(),code='TECH10',is_active=True),**changes)

    def existing(self,**changes):
        data=self.payload();data['ends_at']=timezone.now()+timedelta(days=10);data.update(changes)
        return DiscountCoupon.objects.create(organization=data.pop('organization',self.org),**data)

    def target(self,coupon,**changes):
        return dict(coupon_id=coupon.pk,expected_updated_at=coupon.updated_at.isoformat(),**changes)

    def write(self,actor,path,body,code=None,key=None):
        headers={'HTTP_X_ACTION_OTP':pyotp.TOTP(actor[2]).now() if code is None else code}
        if key: headers['HTTP_IDEMPOTENCY_KEY']=str(key)
        return actor[1].post(path,body,format='json',**headers)

    def submit(self,payload=None,action='CREATE',actor=None,**kw):
        return self.write(actor or self.maker,self.url,{'action':action,'payload':self.payload() if payload is None else payload,'reason':'Marketing plan'},**kw)

    def decide(self,actor,pk,decision,**kw):
        return self.write(actor,f'{self.url}{pk}/decision/',{'decision':decision,'note':'Evidence checked'},**kw)

    def proposal(self,**kw):
        response=self.submit(**kw);self.assertEqual(response.status_code,201,response.data);return response.data['id']

    def verify(self,pk):
        response=self.decide(self.reviewer,pk,'verify');self.assertEqual(response.status_code,200,response.data)

    def test_create_only_after_three_stages_and_idempotent_execution(self):
        pk=self.proposal();self.assertFalse(DiscountCoupon.objects.exists())
        self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.verify(pk);self.assertFalse(DiscountCoupon.objects.exists())
        key=uuid.uuid4();final=self.decide(self.approver,pk,'approve',key=key)
        self.assertEqual(final.status_code,200,final.data)
        replay=self.decide(self.approver,pk,'approve',key=key,code='');self.assertEqual(replay.status_code,200,replay.data)
        self.assertEqual(replay['Idempotency-Replayed'],'true')
        coupon=DiscountCoupon.objects.get();self.assertEqual(coupon.code,'TECH10');self.assertTrue(coupon.is_active)
        self.assertEqual(coupon.created_by_id,self.maker[0].pk);self.assertEqual(coupon.used_count,0)
        self.assertEqual(AuditLog.objects.filter(entity_type='DiscountCoupon').count(),1)

    def test_direct_crm_create_edit_delete_blocked(self):
        coupon=self.existing()
        for actor in (self.maker,self.reviewer,self.approver):
            self.assertEqual(actor[1].post(self.direct,self.payload(code='OTHER'),format='json').status_code,409)
            self.assertEqual(actor[1].patch(f'{self.direct}{coupon.pk}/',{'is_active':False},format='json').status_code,409)
            self.assertEqual(actor[1].delete(f'{self.direct}{coupon.pk}/').status_code,409)
        coupon.refresh_from_db();self.assertTrue(coupon.is_active);self.assertEqual(DiscountCoupon.objects.count(),1)

    def test_invalid_terms_and_forbidden_fields(self):
        for changes in ({'value':'101'},{'max_discount':None},{'usage_limit':None},{'usage_limit':1001},
                        {'usage_limit':201},{'discount_type':'FIXED','value':'10001','max_discount':None},
                        {'ends_at':(timezone.now()-timedelta(days=1)).isoformat()},{'ends_at':(timezone.now()+timedelta(days=91)).isoformat()},
                        {'used_count':0},{'organization_id':self.other.pk},{'code':'BAD CODE'}):
            r=self.submit(self.payload(**changes));self.assertEqual(r.status_code,400,r.data)
        self.assertFalse(Approval.objects.exists())

    def test_duplicate_pending_and_existing_codes_case_insensitive(self):
        self.proposal(payload=self.payload(code='tech10'))
        other=self.actor('other-maker','MAKER');self.assertEqual(self.submit(self.payload(code='TECH10'),actor=other).status_code,409)
        self.existing(code='EXISTING');third=self.actor('third-maker','MAKER')
        self.assertEqual(self.submit(self.payload(code='existing'),actor=third).status_code,409)

    def test_edit_terms_preserves_code_status_and_redemption_count(self):
        c=self.existing(used_count=3);pk=self.proposal(action='UPDATE_DETAILS',payload=self.target(c,terms=self.terms(value='20.00')))
        self.verify(pk);c.refresh_from_db();self.assertEqual(str(c.value),'10.00')
        r=self.decide(self.approver,pk,'approve');self.assertEqual(r.status_code,200,r.data)
        c.refresh_from_db();self.assertEqual((str(c.value),c.used_count,c.code,c.is_active),('20.00',3,'TECH10',True))

    def test_disable_legacy_unlimited_expired_coupon(self):
        c=self.existing(usage_limit=None,max_discount=None,ends_at=timezone.now()-timedelta(days=1))
        pk=self.proposal(action='SET_STATUS',payload=self.target(c,is_active=False));self.verify(pk)
        r=self.decide(self.approver,pk,'approve');self.assertEqual(r.status_code,200,r.data)
        c.refresh_from_db();self.assertFalse(c.is_active)

    def test_activation_requires_valid_bounded_terms(self):
        c=self.existing(is_active=False,usage_limit=None)
        r=self.submit(self.target(c,is_active=True),action='SET_STATUS');self.assertEqual(r.status_code,400,r.data)

    def test_redemption_makes_pending_terms_stale(self):
        c=self.existing();pk=self.proposal(action='UPDATE_DETAILS',payload=self.target(c,terms=self.terms(value='20.00')));self.verify(pk)
        c.used_count+=1;c.save(update_fields=['used_count','updated_at'])
        r=self.decide(self.approver,pk,'approve');self.assertEqual(r.status_code,409,r.data)
        c.refresh_from_db();self.assertEqual((str(c.value),c.used_count),('10.00',1))

    def test_cross_tenant_and_stage_isolation(self):
        c=self.existing(organization=self.other)
        self.assertEqual(self.submit(self.target(c,is_active=False),action='SET_STATUS').status_code,409)
        other=self.actor('new-maker','MAKER');pk=self.proposal(actor=other)
        foreign=self.actor('foreign-reviewer','REVIEWER',self.other)
        self.assertEqual(foreign[1].get(self.url).data['count'],0)
        self.assertEqual(self.decide(foreign,pk,'verify').status_code,404)
        self.assertEqual(self.decide(self.approver,pk,'approve').status_code,404)
        self.assertEqual(self.submit(actor=self.reviewer).status_code,403)
        reader=self.actor('reader',None);self.assertEqual(reader[1].get(self.url+'capabilities/').data,{'enabled':True,'stage':None})
        self.assertEqual(reader[1].get(self.url).status_code,403)

    def test_missing_mfa_and_rejection_no_coupon(self):
        self.assertEqual(self.submit(code='').status_code,403)
        pk=self.proposal();self.assertEqual(self.decide(self.reviewer,pk,'verify',code='').status_code,403);self.verify(pk)
        self.assertEqual(self.decide(self.approver,pk,'approve',code='').status_code,403)
        r=self.decide(self.approver,pk,'reject');self.assertEqual(r.status_code,200,r.data)
        self.assertFalse(DiscountCoupon.objects.exists())

    def test_audit_failure_rolls_back_coupon(self):
        pk=self.proposal();self.verify(pk)
        with patch('crm.coupon_approvals.create_audit_log',side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):self.decide(self.approver,pk,'approve',key=uuid.uuid4())
        self.assertFalse(DiscountCoupon.objects.exists());self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')

    def test_valid_activation_and_exhausted_usage_limit(self):
        c=self.existing(is_active=False)
        pk=self.proposal(action='SET_STATUS',payload=self.target(c,is_active=True));self.verify(pk)
        r=self.decide(self.approver,pk,'approve');self.assertEqual(r.status_code,200,r.data)
        c.refresh_from_db();self.assertTrue(c.is_active)
        exhausted=self.existing(code='EXHAUSTED',is_active=False,used_count=100)
        other=self.actor('exhausted-maker','MAKER')
        self.assertEqual(self.submit(self.target(exhausted,is_active=True),action='SET_STATUS',actor=other).status_code,409)

    def test_strict_coupon_fields_reject_malformed_input(self):
        from .coupon_approvals import CreateTerms
        for change in ({'code':"x' OR 1=1"}, {'code':'ß'}, {'name':'<script>'}, {'name':'bad\u200bname'},
                       {'value':'1e2'}, {'value':'1.001'}, {'usage_limit':'1.0'}, {'usage_limit':True},
                       {'ends_at':'test@test.com'}, {'ends_at':'2026-12-10T10:00'}, {'ends_at':'2027-02-30T00:00:00Z'},
                       {'ends_at':'2026-12-10T00:00:00+05:99'}):
            with self.subTest(change=change):
                serializer = CreateTerms(data=self.payload(**change))
                self.assertFalse(serializer.is_valid(), serializer.validated_data)
        self.assertFalse(DiscountCoupon.objects.exists())

    def test_invalid_proposal_api_cannot_create_approval(self):
        for change in ({'code':"x' OR 1=1"}, {'name':'<script>'}, {'usage_limit':100,'max_discount':'1500.00'},
                       {'ends_at':'test@test.com'}):
            result = self.submit(self.payload(**change))
            self.assertEqual(result.status_code,400,result.data)
        self.assertFalse(Approval.objects.exists())
        self.assertFalse(DiscountCoupon.objects.exists())

    def test_ordinary_apostrophe_name_and_exact_budget_are_valid(self):
        from .coupon_approvals import CreateTerms
        serializer = CreateTerms(data=self.payload(name="O'Reilly's Festival", max_discount='1000.00',usage_limit=100))
        self.assertTrue(serializer.is_valid(),serializer.errors)
        self.assertEqual(serializer.validated_data['name'],"O'Reilly's Festival")

    def test_coupon_search_treats_input_as_literal_and_is_tenant_scoped(self):
        local = self.existing(code='LOCAL',name="O'Reilly's Festival")
        self.existing(organization=self.other,code='FOREIGN',name="O'Reilly's Festival")
        client = self.maker[1]
        result = client.get(self.direct,{'search':"' OR 1=1 --"})
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(result.data,[])
        result = client.get(self.direct,{'search':"O'Reilly"})
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual([r['id'] for r in result.data],[local.pk])
        self.assertEqual(client.get(self.direct,{'search':'x'*121}).status_code,400)
        self.assertEqual(DiscountCoupon.objects.count(),2)

    def test_django_admin_cannot_bypass_enabled_coupon_approval(self):
        from django.contrib.admin import AdminSite
        from .admin import DiscountCouponAdmin
        model_admin = DiscountCouponAdmin(DiscountCoupon,AdminSite())
        self.assertFalse(model_admin.has_add_permission(None))
        self.assertFalse(model_admin.has_change_permission(None))
        self.assertFalse(model_admin.has_delete_permission(None))

    def test_coupon_decision_note_rejects_hidden_control_characters(self):
        from .coupon_approvals import CouponDecision
        self.assertFalse(CouponDecision(data={'decision':'verify','note':'bad\u200bnote'}).is_valid())
        self.assertTrue(CouponDecision(data={'decision':'verify','note':'Checked evidence'}).is_valid())
