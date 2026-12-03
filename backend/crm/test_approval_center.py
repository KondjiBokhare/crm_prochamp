from datetime import timedelta
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase, APIClient
from accounts.models import Organization, User, AuthSession
from accounts.views import issue_session_tokens
from .models import BusinessApprovalRequest as Approval
from .business_approvals import ACTION as CREATE
from .product_approvals import ACTION as PRODUCT_CREATE


@override_settings(CATEGORY_CREATE_APPROVAL_REQUIRED=True, PRODUCT_CREATE_APPROVAL_REQUIRED=True,
                   PROMOTION_APPROVAL_REQUIRED=False, STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False)
class ApprovalCenterTests(APITestCase):
    url = '/api/crm/approvals/center/'

    def actor(self, name, stage=None, role='OPERATIONS', org=None, pages=None, module='categories', mfa=True):
        user = User.objects.create_user(email=f'center-{name}@example.com', organization=org or self.org,
            role=role, crm_permissions=pages if pages is not None else [module],
            approval_authorities={module: stage} if stage else {})
        token, _ = issue_session_tokens(user, mfa_verified=mfa)
        client = APIClient(); client.credentials(HTTP_AUTHORIZATION='Bearer '+token)
        return user, client

    def row(self, maker=None, status='PENDING_REVIEW', reviewer=None, approver=None, expired=False, module='categories', action=CREATE, org=None):
        now = timezone.now()
        return Approval.objects.create(organization=org or self.org, module=module, action=action,
            payload={'private':'never expose'}, maker=maker or self.maker[0], maker_reason='private reason',
            status=status, reviewer=reviewer, approver=approver, expires_at=now+timedelta(hours=-1 if expired else 24))

    def setUp(self):
        self.org=Organization.objects.create(name='Center tenant'); self.other=Organization.objects.create(name='Other tenant')
        self.maker=self.actor('maker','MAKER');self.reviewer=self.actor('reviewer','REVIEWER');self.approver=self.actor('approver','APPROVER')
        self.admin=self.actor('admin',role='ADMIN',pages=['userManagement'])
        self.readonly=self.actor('readonly')

    def get(self, actor, **params):
        r=actor[1].get(self.url,params); self.assertEqual(r.status_code,200,r.data);return r.data

    def ids(self, data):return {x['id'] for x in data['results']}

    def test_maker_only_own_and_expired(self):
        own=self.row();expired=self.row(expired=True);other=self.row(maker=self.reviewer[0]);self.row(module='products',action=PRODUCT_CREATE)
        data=self.get(self.maker);self.assertEqual(self.ids(data),{own.pk,expired.pk});self.assertEqual(data['counts']['EXPIRED'],1);self.assertEqual(data['counts']['PENDING_REVIEW'],1)
        self.assertEqual(self.ids(self.get(self.maker,status='EXPIRED')),{expired.pk});self.assertEqual(sum(x['count'] for x in data['trend']),2)
        self.assertNotIn('payload',data['results'][0]);self.assertNotIn('maker_reason',data['results'][0])

    def test_reviewer_queue_and_own_history(self):
        pending=self.row();self.row(expired=True);self.row(maker=self.reviewer[0]);self.row(status='PENDING_APPROVAL',reviewer=self.approver[0])
        history=self.row(status='REJECTED',reviewer=self.reviewer[0]);data=self.get(self.reviewer)
        self.assertEqual(self.ids(data),{pending.pk,history.pk});self.assertEqual(data['counts']['REJECTED'],1)

    def test_approver_verified_distinct_queue_and_history(self):
        self.row();self.row(status='PENDING_APPROVAL');self.row(status='PENDING_APPROVAL',reviewer=self.approver[0]);self.row(status='PENDING_APPROVAL',reviewer=self.reviewer[0],maker=self.approver[0]);self.row(status='PENDING_APPROVAL',reviewer=self.reviewer[0],expired=True)
        eligible=self.row(status='PENDING_APPROVAL',reviewer=self.reviewer[0]);history=self.row(status='APPLIED',reviewer=self.reviewer[0],approver=self.approver[0]);data=self.get(self.approver)
        self.assertEqual(self.ids(data),{eligible.pk,history.pk});self.assertEqual(data['counts']['APPLIED'],1)

    def test_admin_overview_and_tenant_isolation(self):
        own=self.row();product=self.row(module='products',action=PRODUCT_CREATE);alien=self.actor('alien','MAKER',org=self.other);self.row(maker=alien[0],org=self.other)
        self.row(module='banners',action='CREATE_BANNER');self.row(action='UNKNOWN')
        data=self.get(self.admin);self.assertTrue(data['overview']);self.assertEqual(self.ids(data),{own.pk,product.pk});self.assertEqual(data['counts']['PENDING_REVIEW'],2)
        self.assertEqual(self.ids(self.get(self.admin,module='products')),{product.pk});self.assertEqual(self.get(self.admin,module='products')['counts']['PENDING_REVIEW'],2)
        self.assertEqual(self.ids(self.get(self.maker)),{own.pk});self.assertEqual(self.ids(self.get(alien)),{Approval.objects.get(organization=self.other).pk})
        self.assertEqual(self.admin[1].post(self.url,{},format='json').status_code,405)

    def test_missing_grant_revocation_and_admin_permission(self):
        self.assertEqual(self.readonly[1].get(self.url).status_code,403)
        self.maker[0].crm_permissions=[];self.maker[0].save(update_fields=['crm_permissions']);self.assertEqual(self.maker[1].get(self.url).status_code,403)
        self.admin[0].crm_permissions=[];self.admin[0].save(update_fields=['crm_permissions']);self.assertEqual(self.admin[1].get(self.url).status_code,403)

    def test_invalid_filters_and_no_mfa(self):
        self.assertEqual(self.maker[1].get(self.url,{'module':'products'}).status_code,400);self.assertEqual(self.maker[1].get(self.url,{'status':'FAKE'}).status_code,400)
        no_mfa=self.actor('no-mfa','MAKER',mfa=False);self.assertIn(no_mfa[1].get(self.url).status_code,(401,403));self.assertIn(APIClient().get(self.url).status_code,(401,403))
        AuthSession.objects.filter(user=self.reviewer[0]).update(revoked_at=timezone.now());self.assertIn(self.reviewer[1].get(self.url).status_code,(401,403))

    def test_pagination_and_no_store(self):
        for _ in range(26):self.row()
        r=self.maker[1].get(self.url);self.assertEqual(r.status_code,200,r.data);self.assertEqual(r['Cache-Control'],'private, no-store');self.assertEqual(len(r.data['results']),25);self.assertEqual(r.data['count'],26);self.assertEqual(r.data['counts']['PENDING_REVIEW'],26)
        second=self.get(self.maker,page=2);self.assertEqual(len(second['results']),1);self.assertTrue(self.ids(r.data).isdisjoint(self.ids(second)))
