from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from community import membership, store
from community.models import AppUser

H = {'X-Device-Id': 'store-device-01'}
JSON = 'application/json'


def ent(days, grace=None):
    at = lambda d: (timezone.now() + timedelta(days=d)).strftime('%Y-%m-%dT%H:%M:%SZ')
    return {'expires_date': at(days), 'grace_period_expires_date': at(grace) if grace else None}


@override_settings(REVENUECAT_SECRET_KEY='sk_test', REVENUECAT_WEBHOOK_AUTH='Bearer hook')
class StoreTests(TestCase):
    def sync(self, entitlements):
        with patch.object(store, '_fetch', return_value=entitlements):
            return self.client.post('/api/membership/sync/', headers=H)

    def user(self):
        return AppUser.objects.get(device_id=H['X-Device-Id'])

    def test_store_id_is_stable_and_not_device_id(self):
        first = self.client.get('/api/membership/', headers=H).json()
        self.assertEqual(self.client.get('/api/membership/', headers=H).json()['store_user_id'], first['store_user_id'])
        self.assertNotIn(H['X-Device-Id'], first['store_user_id'])
        self.assertEqual(first['store_plan'], 'free')

    def test_subscription_applies_and_expires_without_touching_grants(self):
        body = self.sync({'pro': ent(30), 'plus': ent(30), 'creator': ent(30)}).json()
        self.assertEqual((body['plan'], body['store_plan']), ('pro', 'pro'))
        self.assertTrue(body['api_key'] and body['creator']['subscribed'] and body['creator']['widget_key'])
        AppUser.objects.filter(pk=self.user().pk).update(plan='plus', plan_expires=None, creator=True)
        body = self.sync({'pro': ent(-1)}).json()
        self.assertEqual((body['plan'], body['store_plan']), ('plus', 'free'))
        self.assertIsNone(body['expires'])
        self.assertTrue(body['creator']['active'])
        self.assertFalse(body['creator']['subscribed'])

    def test_grace_period_counts_as_active(self):
        self.assertEqual(self.sync({'plus': ent(-1, grace=3)}).json()['plan'], 'plus')

    def test_expiry_while_reading_does_not_fail(self):
        now = timezone.now()
        user = AppUser(plan='plus', plan_expires=now + timedelta(seconds=1))
        later = now + timedelta(seconds=2)
        with patch.object(membership.timezone, 'now', side_effect=[now, later, later, later]):
            self.assertEqual(membership.plan_expires(user), user.plan_expires)

    def test_points_pass_starts_now_if_it_expired_after_the_check(self):
        self.client.get('/api/me/', headers=H)
        AppUser.objects.filter(pk=self.user().pk).update(
            plan='pro', plan_expires=timezone.now() - timedelta(hours=1), points=10000)
        with patch.object(membership, 'granted_plan', return_value='pro'):  # 판정 직후 만료된 상황
            r = self.client.post('/api/points/redeem/', {'item': 'pro_1d'}, content_type=JSON, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertGreater(self.user().plan_expires, timezone.now() + timedelta(hours=23))

    def test_points_cannot_overlap_a_subscription(self):
        self.sync({'plus': ent(30)})
        AppUser.objects.filter(pk=self.user().pk).update(points=10000)
        r = self.client.post('/api/points/redeem/', {'item': 'plus_1d'}, content_type=JSON, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn('구독 중', str(r.json()))
        r = self.client.post('/api/points/redeem/', {'item': 'pro_1d'}, content_type=JSON, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(membership.plan_of(self.user()), 'pro')

    def test_webhook_refreshes_known_users_only_with_auth(self):
        uid = self.client.get('/api/membership/', headers=H).json()['store_user_id']
        url = '/api/webhooks/revenuecat/'
        body = {'event': {'type': 'TRANSFER', 'transferred_from': ['$RCAnonymousID:x'], 'transferred_to': [uid]}}
        with patch.object(store, '_fetch', return_value={'plus': ent(30)}) as fetch:
            self.assertEqual(self.client.post(url, body, content_type=JSON).status_code, 403)
            self.assertEqual(self.client.post(url, body, content_type=JSON,
                                              headers={'Authorization': 'Bearer nope'}).status_code, 403)
            fetch.assert_not_called()
            auth = {'Authorization': 'Bearer hook'}
            self.assertEqual(self.client.post(url, body, content_type=JSON, headers=auth).status_code, 200)
            self.assertEqual(self.client.post(url, {}, content_type=JSON, headers=auth).status_code, 400)
        self.assertEqual(self.user().store_plan, 'plus')
        with patch.object(store, '_fetch', side_effect=store.StoreError('x')):
            self.assertEqual(self.client.post(url, body, content_type=JSON, headers=auth).status_code, 503)

    @override_settings(REVENUECAT_SECRET_KEY='')
    def test_sync_without_key_changes_nothing(self):
        self.assertEqual(self.client.post('/api/membership/sync/', headers=H).status_code, 503)
        self.assertEqual(self.user().store_plan, 'free')
