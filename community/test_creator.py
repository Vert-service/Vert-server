from datetime import timedelta

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from community.models import AppUser
from matches.models import League, Team

H = {'X-Device-Id': 'creator-device-01'}


class CreatorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.lg = League.objects.create(code='CR', name='크리', season='2026/27', top_spots=1, relegation_spots=1)
        cls.a = Team.objects.create(league=cls.lg, name='<b>Aaa</b>', short_name='AAA', points=3)
        Team.objects.create(league=cls.lg, name='Bbb', short_name='BBB')

    def setUp(self):
        cache.clear()

    def info(self):
        return self.client.get('/api/membership/', headers=H).json()['creator']

    def grant(self, **kwargs):
        self.info()  # 유저 생성
        call_command('grant_creator', H['X-Device-Id'], verbosity=0, stdout=__import__('io').StringIO(), **kwargs)
        return AppUser.objects.get(device_id=H['X-Device-Id'])

    def rename(self, name):
        return self.client.patch('/api/creator/', {'channel_name': name}, content_type='application/json', headers=H)

    def widget(self, key, query=''):
        return self.client.get(f'/api/widget/{self.lg.id}/?key={key}{query}')

    def test_inactive_user_has_no_keys_or_settings(self):
        info = self.info()
        self.assertEqual((info['active'], info['widget_key'], info['api_key']), (False, None, None))
        self.assertTrue(info['features'])
        self.assertEqual(self.rename('채널').status_code, 403)
        self.assertEqual(self.widget('').status_code, 403)

    def test_grant_keeps_tier_and_opens_api(self):
        user = self.grant()
        self.assertEqual(user.plan, 'free')
        self.assertEqual(self.info()['widget_key'], user.widget_key)
        r = self.client.post(f'/api/pro/leagues/{self.lg.id}/simulate/', {'simulations': 100},
                             content_type='application/json', headers={'X-Api-Key': user.api_key})
        self.assertEqual(r.status_code, 200)

    def test_channel_name_is_validated(self):
        self.grant()
        self.assertEqual(self.rename('  내\n채널 ').json()['channel_name'], '내 채널')
        self.assertEqual(self.rename('가' * 21).status_code, 400)
        self.assertEqual(self.rename(3).status_code, 400)

    def test_widget_can_be_framed_and_escapes_text(self):
        user = self.grant()
        self.rename('<i>채널')
        r = self.widget(user.widget_key)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('X-Frame-Options', r.headers)
        html = r.content.decode()
        self.assertIn('&lt;b&gt;Aaa', html)
        self.assertIn('&lt;i&gt;채널 · Vert', html)
        self.assertNotIn(user.api_key, html)
        team = self.widget(user.widget_key, f'&team={self.a.id}&theme=light').content.decode()
        self.assertIn('강등', team)
        self.assertIn('#ffffff', team)
        self.assertEqual(self.widget(user.widget_key, '&team=abc').status_code, 404)
        # 위젯 키로는 API 를 쓸 수 없다
        r = self.client.post(f'/api/pro/leagues/{self.lg.id}/simulate/', {}, headers={'X-Api-Key': user.widget_key})
        self.assertEqual(r.status_code, 403)

    def test_expired_or_revoked_stops_working(self):
        user = self.grant(days=30)
        self.assertTrue(self.info()['expires'])
        AppUser.objects.filter(pk=user.pk).update(creator_expires=timezone.now() - timedelta(seconds=1))
        self.assertFalse(self.info()['active'])
        self.assertEqual(self.widget(user.widget_key).status_code, 403)
        self.grant(revoke=True)
        self.assertEqual(self.widget(user.widget_key).status_code, 403)
