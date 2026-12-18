from django.core.management import call_command
from django.test import TestCase

from community.models import AppUser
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

    def test_alert_title_over(self):
        self.client.patch('/api/me/', {'favorite_team_id': self.ars.id}, content_type='application/json', headers=H)
        self.post('/api/alerts/rules/', {'kind': 'title_over', 'league': self.lg.id, 'team': self.ars.id, 'threshold': 1})
        self.assertEqual(self.post('/api/alerts/check/', {}).json()['created'], 1)
        self.assertEqual(self.post('/api/alerts/check/', {}).json()['created'], 0)  # 중복 방지
        self.assertEqual(len(self.client.get('/api/notifications/', headers=H).json()), 1)

    def test_pro_gate(self):
        self.assertEqual(self.post(f'/api/pro/leagues/{self.lg.id}/simulate/', {}).status_code, 403)
        self.client.get('/api/me/', headers=H)
        call_command('grant_pro', 'test-device-0001', verbosity=0)
        key = AppUser.objects.get(device_id='test-device-0001').api_key
        r = self.post(f'/api/pro/leagues/{self.lg.id}/simulate/',
                      {'simulations': 20000, 'team_params': {str(self.ars.id): {'attack': 2.0}}},
                      headers={'X-Api-Key': key})
        self.assertEqual(r.json()['simulations'], 20000)
        self.assertEqual(self.client.get(f'/api/pro/embed/{self.lg.id}/?key={key}').status_code, 200)
