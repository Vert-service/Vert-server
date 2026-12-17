from django.core.management import call_command
from django.test import TestCase

from matches.models import League, Team

H = {'X-Device-Id': 'test-device-0001'}


class CommunityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.lg = League.objects.get(code='EPL')
        cls.ars = Team.objects.get(league=cls.lg, short_name='ARS')

    def post(self, url, body, headers=H):
        return self.client.post(url, body, content_type='application/json', headers=headers)

    def test_requires_device_id(self):
        self.assertEqual(self.client.get('/api/me/').status_code, 403)

    def test_predict_settle_tier(self):
        r = self.post(f'/api/leagues/{self.lg.id}/predictions/',
                      {'team': self.ars.id, 'kind': 'champion', 'confidence': 40, 'stake': 100})
        self.assertEqual(r.status_code, 200)
        call_command('settle_season', 'EPL', 'ARS', verbosity=0)
        me = self.client.get('/api/me/', headers=H).json()
        self.assertEqual(me['tier'], '인간 옵타')
        self.assertGreater(me['points'], 1000)

    def test_stake_limit(self):
        r = self.post(f'/api/leagues/{self.lg.id}/predictions/',
                      {'team': self.ars.id, 'kind': 'champion', 'confidence': 40, 'stake': 99999})
        self.assertEqual(r.status_code, 400)

    def test_crowd_and_overconfidence(self):
        call_command('seed_demo_community', verbosity=0)
        c = self.client.get(f'/api/leagues/{self.lg.id}/crowd/').json()
        self.assertTrue(c['headline'])
        o = self.client.get(f'/api/leagues/{self.lg.id}/overconfidence/').json()
        self.assertTrue(all(row['index'] > 0 for row in o))
