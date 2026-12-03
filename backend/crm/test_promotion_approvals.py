"""Targeted PostgreSQL tests for banner and homepage publication approvals."""
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
from zoneinfo import ZoneInfo
from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase, APIClient
from accounts.models import Organization
from .models import Banner, HomepagePromotionSettings, Product, Category, BusinessApprovalRequest as Approval
from .promotion_approvals import CREATE, EDIT, ACTIVATE, PAUSE, DELETE, UPDATE
from . import test_return_approvals as return_fixtures
from . import test_order_fulfillment_approvals as fulfillment_fixtures


@skipUnless(connection.vendor=='postgresql','Requires PostgreSQL tenant locks')
@override_settings(PROMOTION_APPROVAL_REQUIRED=True,ACTION_QUOTA_ENABLED=False,STAFF_TOTP_REQUIRED=True)
class PromotionApprovalTests(APITestCase):
    write=return_fixtures.ReturnApprovalTests.write
    url='/api/crm/approvals/banners/'
    home='/api/crm/approvals/homepage-promotions/'
    def actor(self,name,role,stage,org=None):
        user,client,secret=fulfillment_fixtures.FulfillmentTests.actor(self,name,role,None,org)
        user.crm_permissions=['banners','homepagePromotions'];user.approval_authorities={m:stage for m in user.crm_permissions} if stage else {}
        user.save(update_fields=['crm_permissions','approval_authorities']);return user,client,secret
    def setUp(self):
        cache.clear();self.org=Organization.objects.create(name='Promotion tenant');self.other=Organization.objects.create(name='Other promotion tenant')
        self.maker=self.actor('promotion-maker','MARKETING','MAKER');self.reviewer=self.actor('promotion-reviewer','OPERATIONS','REVIEWER');self.approver=self.actor('promotion-approver','FINANCE','APPROVER');self.readonly=self.actor('promotion-readonly','MARKETING',None)
    def details(self,**kw):
        today=timezone.localdate(timezone=ZoneInfo('Asia/Kolkata'))
        return {'name':'Upgrade week','title':'Build your PC','placement':'HERO','background_color':'#061a3c','text_color':'#ffffff','start_date':today.isoformat(),'end_date':(today+timedelta(days=7)).isoformat(),**kw}
    def submit(self,action=CREATE,payload=None,actor=None,base=None,**kw):
        return self.write(actor or self.maker,base or self.url,{'action':action,'payload':self.details() if payload is None else payload,'reason':'Reviewed publication evidence.'},**kw)
    def proposal(self,action=CREATE,payload=None,base=None):
        r=self.submit(action,payload,base=base);self.assertEqual(r.status_code,201,r.data);return r.data['id']
    def decide(self,actor,pk,decision,base=None):return self.write(actor,f'{base or self.url}{pk}/decision/',{'decision':decision,'note':'Checked publication evidence.'})
    def approve(self,pk,base=None):
        r=self.decide(self.reviewer,pk,'verify',base);self.assertEqual(r.status_code,200,r.data)
        r=self.decide(self.approver,pk,'approve',base);self.assertEqual(r.status_code,200,r.data);return r
    def draft(self):self.approve(self.proposal());return Banner.objects.get(organization=self.org)
    def target(self,row):
        r=self.maker[1].get(self.url+'targets/');self.assertEqual(r.status_code,200,r.data);t=next(x for x in r.data['results'] if x['banner_id']==row.pk);return {'banner_id':row.pk,'expected_fingerprint':t['fingerprint']}
    def home_payload(self,**kw):
        r=self.maker[1].get(self.home+'targets/');self.assertEqual(r.status_code,200,r.data)
        return {'expected_fingerprint':r.data['results'][0]['fingerprint'],'details':{'enabled':True,'selection_mode':'AUTO','featured_product_ids':[],'section_title':'Featured PC parts','subtitle':'Curated picks',**kw}}
    def product(self,org):
        c=Category.objects.create(organization=org,name='GPU');return Product.objects.create(organization=org,category=c,name='GPU',sku='GPU-1',brand='Demo',price=5000,stock=4,status='Active')
    def test_create_then_activate_pause_edit_delete(self):
        pk=self.proposal();self.assertFalse(Banner.objects.exists());self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.approve(pk);row=Banner.objects.get();self.assertEqual(row.status,'Draft')
        self.approve(self.proposal(ACTIVATE,self.target(row)));row.refresh_from_db();self.assertEqual(row.status,'Active')
        self.assertEqual(self.submit(DELETE,self.target(row)).status_code,409)
        self.approve(self.proposal(PAUSE,self.target(row)));row.refresh_from_db();self.assertEqual(row.status,'Paused')
        self.approve(self.proposal(EDIT,{**self.target(row),'details':self.details(title='Updated')}));row.refresh_from_db();self.assertEqual(row.title,'Updated');self.assertEqual(row.status,'Paused')
        self.approve(self.proposal(DELETE,self.target(row)));self.assertFalse(Banner.objects.exists())
    def test_reject_unsafe_urls_and_injected_status(self):
        for target in ('//outside.example','/%2foutside.example','/\\outside.example','https://outside.example','javascript:alert(1)'):
            self.assertEqual(self.submit(payload=self.details(target_url=target)).status_code,400,target)
        for image in ('http://example.com/a.png','https://user:pass@example.com/a.png','https://example.com:444/a.png'):
            self.assertEqual(self.submit(payload=self.details(image_url=image)).status_code,400,image)
        self.assertEqual(self.submit(payload=self.details(status='Active')).status_code,400)
    def test_duplicate_replay_mfa_and_rejection(self):
        import uuid
        self.assertEqual(self.submit(actor=self.readonly).status_code,403);self.assertEqual(self.submit(otp=False).status_code,403)
        key=uuid.uuid4();r=self.submit(key=key);self.assertEqual(r.status_code,201,r.data);pk=r.data['id'];self.assertEqual(self.submit(key=key,otp=False).data['id'],pk)
        self.assertEqual(self.submit(payload=self.details(name='UPGRADE WEEK')).status_code,409)
        self.assertEqual(self.decide(self.reviewer,pk,'verify').status_code,200);self.assertEqual(self.decide(self.approver,pk,'reject').status_code,200);self.assertFalse(Banner.objects.exists())
    def test_stale_and_cross_tenant(self):
        row=self.draft();pk=self.proposal(ACTIVATE,self.target(row));self.assertEqual(self.decide(self.reviewer,pk,'verify').status_code,200)
        row.title='Changed';row.save();self.assertEqual(self.decide(self.approver,pk,'approve').status_code,409);row.refresh_from_db();self.assertEqual(row.status,'Draft')
        alien=Banner.objects.create(organization=self.other,**self.details(name='Alien'));self.assertEqual(self.submit(ACTIVATE,{'banner_id':alien.pk,'expected_fingerprint':'a'*64}).status_code,409)
    def test_direct_api_bypass_blocked(self):
        row=self.draft();c=self.maker[1];data={'name':'Direct','title':'Direct','startDate':row.start_date.isoformat(),'endDate':row.end_date.isoformat()}
        self.assertEqual(c.post('/api/crm/banners/',data,format='json').status_code,409)
        self.assertEqual(c.patch(f'/api/crm/banners/{row.pk}/',{'title':'Bypass'},format='json').status_code,409)
        self.assertEqual(c.patch(f'/api/crm/banners/{row.pk}/status/',{'status':'Active'},format='json').status_code,409)
        self.assertEqual(c.patch('/api/crm/homepage-promotions/',{'enabled':False},format='json').status_code,409)
    def test_homepage_products_and_no_write_before_approval(self):
        product=self.product(self.org);alien=self.product(self.other)
        self.assertEqual(self.submit(UPDATE,self.home_payload(selection_mode='MANUAL',featured_product_ids=[alien.pk]),base=self.home).status_code,409)
        pk=self.proposal(UPDATE,self.home_payload(selection_mode='MANUAL',featured_product_ids=[product.pk]),self.home);self.assertFalse(HomepagePromotionSettings.objects.exists())
        self.approve(pk,self.home);obj=HomepagePromotionSettings.objects.get();self.assertEqual(obj.featured_product_ids,[product.pk]);self.assertEqual(obj.updated_by_id,self.approver[0].pk)
    def test_homepage_stale_stock_and_duplicate(self):
        p=self.product(self.org);payload=self.home_payload(selection_mode='MANUAL',featured_product_ids=[p.pk]);pk=self.proposal(UPDATE,payload,self.home)
        self.assertEqual(self.submit(UPDATE,payload,base=self.home).status_code,409);self.assertEqual(self.decide(self.reviewer,pk,'verify',self.home).status_code,200)
        p.stock=0;p.save();self.assertEqual(self.decide(self.approver,pk,'approve',self.home).status_code,409);self.assertFalse(HomepagePromotionSettings.objects.exists())
    def test_cache_invalidation_and_publication(self):
        from .storefront_utils import storefront_cache_key,invalidate_storefront_cache
        with override_settings(STOREFRONT_ORGANIZATION_ID=self.org.pk):
            row=self.draft();client=APIClient();url='/api/storefront/banners/?placement=HERO';self.assertEqual(client.get(url).data,[])
            pk=self.proposal(ACTIVATE,self.target(row))
            with self.captureOnCommitCallbacks(execute=True):self.approve(pk)
            self.assertEqual(client.get(url).data[0]['id'],row.pk)
            for placement in ('All','HERO','PROMO'):cache.set(storefront_cache_key('banners',self.org.pk,'placement='+placement),['stale'],60)
            invalidate_storefront_cache(self.org.pk)
            for placement in ('All','HERO','PROMO'):self.assertIsNone(cache.get(storefront_cache_key('banners',self.org.pk,'placement='+placement)))
    def test_atomic_audit_failure(self):
        pk=self.proposal();self.assertEqual(self.decide(self.reviewer,pk,'verify').status_code,200)
        with patch('crm.promotion_approvals.create_audit_log',side_effect=RuntimeError('audit failure')):
            with self.assertRaises(RuntimeError):self.decide(self.approver,pk,'approve')
        self.assertFalse(Banner.objects.exists());self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
