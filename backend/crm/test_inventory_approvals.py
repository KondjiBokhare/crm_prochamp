import uuid
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.mfa_service import cipher
from accounts.models import Organization, TotpDevice, User
from accounts.views import issue_session_tokens
from .models import ApprovalActionReceipt, AuditLog, BusinessApprovalRequest as Approval, Category, Product, StockMovement


@override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class InventoryApprovalTests(APITestCase):
    url = '/api/crm/approvals/inventory/'
    direct = '/api/crm/inventory/movements/'

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Inventory A')
        self.other = Organization.objects.create(name='Inventory B')
        self.product = self.make_product(self.org)
        self.maker = self.actor('maker', 'MAKER')
        self.reviewer = self.actor('reviewer', 'REVIEWER')
        self.approver = self.actor('approver', 'APPROVER')

    def make_product(self, org, sku='SKU-1', stock=20):
        category = Category.objects.create(organization=org, name=f'Category {sku}')
        return Product.objects.create(organization=org, category=category, name='GPU', sku=sku,
                                      brand='Demo', price='5000', stock=stock, status='Active')

    def actor(self, name, stage, org=None, module='inventory'):
        user = User.objects.create_user(email=f'inventory-{name}@example.com', organization=org or self.org,
            role='OPERATIONS', crm_permissions=[module], approval_authorities={module: stage} if stage else {})
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(), encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token, _ = issue_session_tokens(user, mfa_verified=True)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return user, client, secret

    def payload(self, product=None, **changes):
        p = product or self.product
        return dict({'product_id':p.pk,'expected_updated_at':p.updated_at.isoformat(),'expected_stock':p.stock,
                     'direction':'ADD','quantity':5,'movement_type':'RESTOCK'}, **changes)

    def write(self, actor, path, body, code=None, key=None):
        headers = {'HTTP_X_ACTION_OTP':pyotp.TOTP(actor[2]).now() if code is None else code}
        if key:
            headers['HTTP_IDEMPOTENCY_KEY'] = str(key)
        return actor[1].post(path, body, format='json', **headers)

    def submit(self, payload=None, actor=None, **kw):
        return self.write(actor or self.maker, self.url, {'action':'ADJUST_STOCK','payload':self.payload() if payload is None else payload,'reason':'Invoice INV-1'}, **kw)

    def decide(self, actor, pk, decision, **kw):
        return self.write(actor, f'{self.url}{pk}/decision/', {'decision':decision,'note':'Evidence checked'}, **kw)

    def proposal(self, payload=None):
        response=self.submit(payload)
        self.assertEqual(response.status_code,201,response.data)
        return response.data['id']

    def verify(self, pk):
        response=self.decide(self.reviewer,pk,'verify')
        self.assertEqual(response.status_code,200,response.data)

    def test_three_stages_and_idempotent_stock_execution(self):
        pk=self.proposal()
        self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,20)
        self.verify(pk)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,20)
        self.assertFalse(StockMovement.objects.exists())
        key=uuid.uuid4()
        result=self.decide(self.approver,pk,'approve',key=key)
        self.assertEqual(result.status_code,200,result.data)
        replay=self.decide(self.approver,pk,'approve',key=key,code='')
        self.assertEqual(replay.status_code,200,replay.data)
        self.assertEqual(replay['Idempotency-Replayed'],'true')
        self.product.refresh_from_db();self.assertEqual(self.product.stock,25)
        movement=StockMovement.objects.get(pk=result.data['result_id'])
        self.assertEqual((movement.stock_before,movement.stock_after,movement.quantity_delta),(20,25,5))
        self.assertEqual(movement.actor_id,self.approver[0].pk)
        self.assertEqual(AuditLog.objects.filter(entity_type='Inventory').count(),1)
        self.assertEqual(StockMovement.objects.count(),1)

    def test_inventory_only_maker_targets_tenant_scoped_and_role_limited(self):
        self.make_product(self.other,sku='FOREIGN')
        result=self.maker[1].get(self.url+'products/?search=GPU')
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual([row['id'] for row in result.data['results']],[self.product.pk])
        self.assertEqual(result.data['results'][0]['updated_at'],self.product.updated_at.isoformat())
        self.assertEqual(self.reviewer[1].get(self.url+'products/').status_code,403)
        self.assertEqual(self.approver[1].get(self.url+'products/').status_code,403)
        self.assertEqual(self.maker[1].get(self.url+'capabilities/').data,{'enabled':True,'stage':'MAKER'})

    def test_legacy_direct_adjustment_and_product_update_blocked(self):
        body={'product_id':self.product.pk,'direction':'ADD','quantity':5,'movement_type':'RESTOCK'}
        for actor in (self.maker,self.reviewer,self.approver):
            self.assertEqual(actor[1].post(self.direct,body,format='json').status_code,409)
        product_actor=self.actor('product-maker','MAKER',module='products')
        self.assertEqual(product_actor[1].patch(f'/api/crm/products/{self.product.pk}/',{'stock':999},format='json').status_code,409)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,20)

    def test_wrong_authority_and_cross_tenant_denied(self):
        foreign=self.make_product(self.other,sku='FOREIGN')
        self.assertEqual(self.submit(self.payload(foreign)).status_code,409)
        other_actor=self.actor('foreign-reviewer','REVIEWER',self.other)
        maker2=self.actor('maker2','MAKER')
        created=self.submit(actor=maker2)
        self.assertEqual(created.status_code,201,created.data)
        pk=created.data['id']
        self.assertEqual(other_actor[1].get(self.url).data['count'],0)
        self.assertEqual(self.decide(other_actor,pk,'verify').status_code,404)
        self.assertEqual(self.decide(maker2,pk,'verify').status_code,403)
        self.assertEqual(self.submit(actor=self.reviewer).status_code,403)
        product_actor=self.actor('product-only','MAKER',module='products')
        self.assertEqual(product_actor[1].get(self.url+'capabilities/').status_code,403)

    def test_invalid_fields_return_injection_and_movement_validation(self):
        for data in (self.payload(stock_after=999),self.payload(direction='REMOVE',movement_type='RESTOCK'),
                     self.payload(movement_type='RETURN'),self.payload(quantity=0),self.payload(quantity=1000001)):
            result=self.submit(data)
            self.assertEqual(result.status_code,400,result.data)
        self.assertFalse(Approval.objects.exists())

    def test_negative_noop_and_excessive_delta_rejected(self):
        for index,data in enumerate((self.payload(direction='REMOVE',movement_type='DAMAGE',quantity=21),
                                     self.payload(direction='SET',movement_type='COUNT_CORRECTION',quantity=20),
                                     self.payload(quantity=10001))):
            result=self.submit(data,actor=self.actor(f'invalid-{index}','MAKER'))
            self.assertEqual(result.status_code,400,result.data)
        self.assertFalse(Approval.objects.exists())

    def test_stale_stock_or_version_blocks_submission_and_final_execution(self):
        stale=self.payload()
        self.product.stock=19;self.product.save(update_fields=['stock','updated_at'])
        self.assertEqual(self.submit(stale).status_code,409)
        fresh=self.submit(actor=self.actor('fresh-maker','MAKER'))
        self.assertEqual(fresh.status_code,201,fresh.data)
        pk=fresh.data['id'];self.verify(pk)
        self.product.stock=18;self.product.save(update_fields=['stock','updated_at'])
        self.assertEqual(self.decide(self.approver,pk,'approve').status_code,409)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,18)
        self.assertFalse(StockMovement.objects.exists())

    def test_count_correction_to_zero_and_rejection(self):
        pk=self.proposal(self.payload(direction='SET',quantity=0,movement_type='COUNT_CORRECTION'))
        self.verify(pk)
        response=self.decide(self.approver,pk,'approve')
        self.assertEqual(response.status_code,200,response.data)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,0)
        self.assertEqual(StockMovement.objects.get().quantity_delta,-20)
        created=self.submit(actor=self.actor('next-maker','MAKER'))
        self.assertEqual(created.status_code,201,created.data)
        reject=self.decide(self.actor('next-reviewer','REVIEWER'),created.data['id'],'reject')
        self.assertEqual(reject.status_code,200,reject.data)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,0)

    def test_duplicate_pending_and_revoked_reviewer_block(self):
        pk=self.proposal()
        self.assertEqual(self.submit(actor=self.actor('duplicate-maker','MAKER')).status_code,409)
        self.verify(pk)
        User.objects.filter(pk=self.reviewer[0].pk).update(approval_authorities={})
        self.assertEqual(self.decide(self.approver,pk,'approve').status_code,409)
        self.assertFalse(StockMovement.objects.exists())

    def test_audit_failure_rolls_back_stock_movement_and_receipt(self):
        pk=self.proposal();self.verify(pk)
        with patch('crm.inventory_approvals.create_audit_log',side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError): self.decide(self.approver,pk,'approve',key=uuid.uuid4())
        self.product.refresh_from_db();self.assertEqual(self.product.stock,20)
        self.assertFalse(StockMovement.objects.exists())
        self.assertFalse(ApprovalActionReceipt.objects.exists())
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')

    def test_tenant_unit_budgets_at_all_stages(self):
        pk=self.proposal()
        other=self.make_product(self.org,sku='SKU-2')
        with patch('crm.inventory_approvals.HOURLY_UNITS',8):
            response=self.submit(self.payload(other),actor=self.actor('over-budget-maker','MAKER'))
            self.assertEqual(response.status_code,409,response.data)
        response=self.submit(self.payload(other),actor=self.actor('second-maker','MAKER'))
        self.assertEqual(response.status_code,201,response.data)
        pk2=response.data['id'];self.verify(pk)
        with patch('crm.inventory_approvals.HOURLY_UNITS',8):
            self.assertEqual(self.decide(self.actor('over-review','REVIEWER'),pk2,'verify').status_code,409)
        self.assertEqual(self.decide(self.actor('second-review','REVIEWER'),pk2,'verify').status_code,200)
        self.assertEqual(self.decide(self.approver,pk,'approve').status_code,200)
        with patch('crm.inventory_approvals.HOURLY_UNITS',8):
            self.assertEqual(self.decide(self.actor('over-final','APPROVER'),pk2,'approve').status_code,409)
        self.assertEqual(StockMovement.objects.count(),1)
        other.refresh_from_db();self.assertEqual(other.stock,20)

    def test_fresh_mfa_required_and_policy_disabled(self):
        self.assertEqual(self.submit(code='').status_code,403)
        pk=self.proposal()
        self.assertEqual(self.decide(self.reviewer,pk,'verify',code='').status_code,403)
        self.verify(pk)
        self.assertEqual(self.decide(self.approver,pk,'approve',code='').status_code,403)
        with override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=False):
            self.assertEqual(self.maker[1].get(self.url+'capabilities/').data,{'enabled':False,'stage':None})
            self.assertEqual(self.maker[1].get(self.url).status_code,404)

    def test_final_rejection_never_changes_stock(self):
        pk=self.proposal();self.verify(pk)
        response=self.decide(self.approver,pk,'reject')
        self.assertEqual(response.status_code,200,response.data)
        self.assertEqual(response.data['status'],'REJECTED')
        self.product.refresh_from_db();self.assertEqual(self.product.stock,20)
        self.assertFalse(StockMovement.objects.exists())

    def test_stock_change_without_timestamp_still_invalidates_proposal(self):
        pk=self.proposal();self.verify(pk)
        Product.objects.filter(pk=self.product.pk).update(stock=19)
        self.assertEqual(self.decide(self.approver,pk,'approve').status_code,409)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,19)
        self.assertFalse(StockMovement.objects.exists())

    def test_read_only_inventory_reports_and_summary_are_tenant_scoped(self):
        self.make_product(self.org,sku='LOW',stock=3)
        self.make_product(self.other,sku='FOREIGN',stock=500)
        reader=self.actor('reader',None)
        self.assertEqual(reader[1].get(self.url+'capabilities/').data,{'enabled':True,'stage':None})
        self.assertEqual(reader[1].get(self.url).status_code,403)
        self.assertEqual(reader[1].get(self.url+'products/').status_code,403)
        self.assertEqual(reader[1].get('/api/crm/inventory/summary/').data,{'products':2,'units':23,'low_stock':1})
        self.assertEqual(reader[1].get(self.direct).status_code,200)
        self.assertEqual(reader[1].post(self.direct,{},format='json').status_code,409)
