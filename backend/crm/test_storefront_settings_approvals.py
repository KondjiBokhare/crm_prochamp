"""Settings publication boundaries and persisted before/after evidence."""
from unittest import skipUnless
from django.core.cache import cache
from django.db import connection
from django.test import SimpleTestCase, override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient, APITestCase
from accounts.models import Organization
from .models import BusinessApprovalRequest, CrmSettings
from .storefront_settings_approvals import validate_settings, UPDATE
from . import test_order_fulfillment_approvals as fulfillment


def details(name='New storefront'):
    sections = {key: {'enabled': True, 'title': 'Title', 'subtitle': 'Subtitle'} for key in ('bestSelling','deals','purposes','brands','benefits')}
    sections.update(hero={'enabled': True}, promos={'enabled': True}, buildPc={'enabled':True,'eyebrow':'Build','titleFirst':'Build','titleHighlight':'PC','description':'Build a PC','buttonText':'Products','buttonUrl':'/products?category=CPUs'})
    return {'brand':{'name':name,'tagline':'Hardware','logoMark':'TG','logoImage':''},'topBar':{'message':'Hello','helpLabel':'Help','trackLabel':'Track'},'contact':{'email':'support@example.com','phone':'','address':'','hours':'Open'},'footer':{'description':'Hardware','links':[{'label':'Returns','path':'/returns'}]},'homepage':{'sections':sections,'purposes':[],'benefits':[],'heroBenefits':['Reliable service']}}


class SettingsValidationTests(SimpleTestCase):
    def test_valid_complete_schema(self):
        self.assertEqual(validate_settings(details()), details())

    def test_reject_unsafe_url_and_logo(self):
        for url in ('https://evil.example','//evil.example','/%2fevil.example','javascript:alert(1)','/\\evil.example'):
            value = details(); value['homepage']['sections']['buildPc']['buttonUrl'] = url
            with self.assertRaises(ValidationError): validate_settings(value)
        for image in ('https://evil.example/logo','data:image/svg+xml;base64,AAAA','data:image/png;base64,AAAA'):
            value = details(); value['brand']['logoImage'] = image
            with self.assertRaises(ValidationError): validate_settings(value)

    def test_reject_unknown_keys_invalid_types_and_footer_routes(self):
        for path, value in (('unknown', True), ('brand', None), ('footer', {'description':'X','links':[{'label':'External','path':'//evil.example'}]})):
            data = details(); data[path] = value
            with self.assertRaises(ValidationError): validate_settings(data)
        data = details(); data['homepage']['sections']['hero']['enabled'] = 'true'
        with self.assertRaises(ValidationError): validate_settings(data)


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL approval locks')
@override_settings(STOREFRONT_SETTINGS_APPROVAL_REQUIRED=True,ACTION_QUOTA_ENABLED=False,STAFF_TOTP_REQUIRED=True)
class StorefrontSettingsApprovalTests(APITestCase):
    url = '/api/crm/approvals/storefront-settings/'
    direct = '/api/crm/storefront-settings/'
    public = '/api/storefront/settings/'
    write = fulfillment.FulfillmentTests.write
    decision = fulfillment.FulfillmentTests.decision

    def actor(self,name,role,stage,org=None):
        user,client,secret=fulfillment.FulfillmentTests.actor(self,name,role,None,org)
        user.crm_permissions=['storefrontSettings']; user.approval_authorities={'storefrontSettings':stage} if stage else {}
        user.save(update_fields=['crm_permissions','approval_authorities'])
        return user,client,secret

    def setUp(self):
        cache.clear()
        self.org=Organization.objects.create(name='Settings tenant')
        self.other=Organization.objects.create(name='Other settings tenant')
        self.record=CrmSettings.objects.create(organization=self.org,data=details('Published old'))
        self.alien=CrmSettings.objects.create(organization=self.other,data=details('Other store'))
        self.maker=self.actor('settings-maker','MARKETING','MAKER')
        self.reviewer=self.actor('settings-reviewer','OPERATIONS','REVIEWER')
        self.approver=self.actor('settings-approver','MANAGEMENT','APPROVER')
        self.readonly=self.actor('settings-reader','MARKETING',None)
        self.foreign=self.actor('settings-foreign','MARKETING','REVIEWER',self.other)
        self.snapshot=self.maker[1].get(self.url+'snapshot/').data

    def body(self):
        return {'action':UPDATE,'payload':{'expected_fingerprint':self.snapshot['fingerprint'],'details':details()},'reason':'Update storefront identity.'}

    def proposal(self):
        response=self.write(self.maker,self.url,self.body()); self.assertEqual(response.status_code,201,response.data);return response.data['id']

    def test_three_distinct_stages_publish_and_history(self):
        with self.settings(STOREFRONT_ORGANIZATION_ID=self.org.pk):
            self.assertEqual(APIClient().get(self.public).data['brand']['name'],'Published old')
            pk=self.proposal()
            self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
            self.record.refresh_from_db();self.assertEqual(self.record.data['brand']['name'],'Published old')
            with self.captureOnCommitCallbacks(execute=True):
                response=self.decision(self.approver,pk,'approve')
            self.assertEqual(response.status_code,200,response.data)
            self.assertEqual(response.data['status'],'APPLIED')
            self.record.refresh_from_db();self.assertEqual(self.record.data,details()); self.assertEqual(self.record.updated_by,self.approver[0])
            self.assertEqual(APIClient().get(self.public).data['brand']['name'],'New storefront')
            history=self.readonly[1].get(self.url+'history/').data['results'];self.assertEqual(len(history),1)
            self.assertEqual(history[0]['payload']['before']['brand']['name'],'Published old')
            self.assertEqual(history[0]['payload']['details'],details())
            self.assertEqual(self.foreign[1].get(self.url+'history/').data['count'],0)
            self.alien.refresh_from_db();self.assertEqual(self.alien.data['brand']['name'],'Other store')

    def test_direct_writes_are_blocked_even_when_policy_disabled(self):
        for enabled in (True,False):
            with self.settings(STOREFRONT_SETTINGS_APPROVAL_REQUIRED=enabled):
                self.assertEqual(self.maker[1].put(self.direct,details(),format='json').status_code,409)
                self.assertEqual(self.maker[1].patch(self.direct,details(),format='json').status_code,409)
        self.record.refresh_from_db();self.assertEqual(self.record.data['brand']['name'],'Published old')

    def test_page_permission_is_not_approval_authority(self):
        self.assertEqual(self.readonly[1].get(self.url+'snapshot/').data['stage'],None)
        self.assertEqual(self.readonly[1].post(self.url,self.body(),format='json').status_code,403)
        self.assertEqual(self.reviewer[1].post(self.url,self.body(),format='json').status_code,403)
        self.readonly[0].crm_permissions=[];self.readonly[0].save(update_fields=['crm_permissions'])
        self.assertEqual(self.readonly[1].get(self.url+'snapshot/').status_code,403)

    def test_other_tenant_cannot_view_or_decide_proposal(self):
        pk=self.proposal()
        self.assertEqual(self.foreign[1].get(self.url).data['count'],0)
        self.assertEqual(self.decision(self.foreign,pk,'verify').status_code,404)
        self.assertEqual(self.decision(self.maker,pk,'verify').status_code,403)

    def test_stale_draft_is_rejected(self):
        self.record.data=details('Changed since read');self.record.save()
        self.assertEqual(self.write(self.maker,self.url,self.body()).status_code,409)
        self.assertFalse(BusinessApprovalRequest.objects.exists())

    def test_stale_final_decision_cannot_overwrite(self):
        pk=self.proposal();self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        self.record.data=details('Changed during review');self.record.save()
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.record.refresh_from_db();self.assertEqual(self.record.data['brand']['name'],'Changed during review')

    def test_final_rejection_keeps_published_settings(self):
        pk=self.proposal();self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        self.assertEqual(self.decision(self.approver,pk,'reject').data['status'],'REJECTED')
        self.record.refresh_from_db();self.assertEqual(self.record.data['brand']['name'],'Published old')

    def test_duplicate_pending_proposal_denied(self):
        self.proposal()
        other=self.actor('settings-maker2','MARKETING','MAKER')
        self.assertEqual(self.write(other,self.url,self.body()).status_code,409)

    def test_missing_action_mfa_cannot_submit(self):
        self.assertEqual(self.write(self.maker,self.url,self.body(),otp=False).status_code,403)
        self.assertFalse(BusinessApprovalRequest.objects.exists())
