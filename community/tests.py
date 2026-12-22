import os
from datetime import timedelta
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from community.models import AppUser
from matches.models import League, Match, Team
from matches.names import team_ko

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

    def test_edit_within_a_second_is_reported_as_edited(self):
        url = f'/api/leagues/{self.lg.id}/predictions/'
        body = {'team': self.ars.id, 'kind': 'champion', 'confidence': 40, 'stake': 100}
        t0 = timezone.now()
        with patch('django.utils.timezone.now', return_value=t0):
            self.post(url, body)
        self.assertFalse(self.client.get(url, headers=H).json()[0]['edited'])
        with patch('django.utils.timezone.now', return_value=t0 + timedelta(milliseconds=300)):
            self.post(url, {**body, 'confidence': 41})
        self.assertTrue(self.client.get(url, headers=H).json()[0]['edited'])

    def test_settled_prediction_cannot_be_changed(self):
        url = f'/api/leagues/{self.lg.id}/predictions/'
        body = {'team': self.ars.id, 'kind': 'champion', 'confidence': 40, 'stake': 100}
        self.post(url, body)
        call_command('settle_season', 'EPL', 'ARS', verbosity=0)
        before = self.client.get(url, headers=H).json()[0]
        self.assertEqual(self.post(url, {**body, 'confidence': 90}).status_code, 400)
        self.assertEqual(self.post(url, {**body, 'stake': 200}).status_code, 400)
        self.assertEqual(self.post(url, body).status_code, 200)  # 같은 값은 그대로 허용
        self.assertEqual(self.client.get(url, headers=H).json()[0], before)

    def test_prediction_timestamps_for_proof_card(self):
        url = f'/api/leagues/{self.lg.id}/predictions/'
        body = {'team': self.ars.id, 'kind': 'champion', 'confidence': 40, 'stake': 100}
        t0 = timezone.now()
        with patch('django.utils.timezone.now', return_value=t0):
            self.post(url, body)
        first = self.client.get(url, headers=H).json()[0]
        self.assertEqual((first['created'], first['updated'], first['edited']), (first['created'], first['created'], False))

        with patch('django.utils.timezone.now', return_value=t0 + timedelta(hours=1)):
            self.post(url, body)  # 같은 값은 그대로 둔다
        same = self.client.get(url, headers=H).json()[0]
        self.assertEqual((same['updated'], same['ai_prob']), (first['updated'], first['ai_prob']))

        with patch('django.utils.timezone.now', return_value=t0 + timedelta(hours=2)):
            self.post(url, {**body, 'confidence': 60})
        edited = self.client.get(url, headers=H).json()[0]
        self.assertEqual(edited['created'], first['created'])
        self.assertGreater(edited['updated'], first['updated'])
        self.assertTrue(edited['edited'])
        self.assertEqual(edited['confidence'], 60)

        with patch('django.utils.timezone.now', return_value=t0 + timedelta(days=5)):
            call_command('settle_season', 'EPL', 'ARS', verbosity=0)
        settled = self.client.get(url, headers=H).json()[0]
        self.assertTrue(settled['settled'])
        self.assertEqual(settled['updated'], edited['updated'])  # 정산은 예측을 바꾼 것이 아니다

    def test_alert_title_over(self):
        self.client.patch('/api/me/', {'favorite_team_id': self.ars.id}, content_type='application/json', headers=H)
        # 기본 우승 확률 알림은 끄고 직접 만든 규칙만 확인
        self.client.patch('/api/alerts/preferences/', {'title_enabled': False}, content_type='application/json', headers=H)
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
        embed = self.client.get(f'/api/pro/embed/{self.lg.id}/?key={key}')
        self.assertEqual(embed.status_code, 200)
        self.assertEqual(embed.headers['X-Frame-Options'], 'DENY')  # API 키 주소는 iframe 에 못 넣는다
        widget_key = self.client.get('/api/membership/', headers=H).json()['widget_key']
        self.assertEqual(self.client.get('/api/membership/', headers=H).json()['widget_key'], widget_key)
        public = self.client.get(f'/api/pro/embed/{self.lg.id}/?key={widget_key}')
        self.assertEqual(public.status_code, 200)
        self.assertNotIn('X-Frame-Options', public.headers)
        self.assertNotIn(key, public.content.decode())
        r = self.post(f'/api/pro/leagues/{self.lg.id}/simulate/', {}, headers={'X-Api-Key': widget_key})
        self.assertEqual(r.status_code, 403)
        AppUser.objects.filter(device_id='test-device-0001').update(plan='free')
        self.assertEqual(self.client.get(f'/api/pro/embed/{self.lg.id}/?key={widget_key}').status_code, 403)


class DefaultAlertTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.lg = League.objects.get(code='EPL')
        cls.match = Match.objects.filter(league=cls.lg).first()

    def test_preferences_default_and_validation(self):
        r = self.client.get('/api/alerts/preferences/', headers=H).json()
        self.assertEqual((r['title_threshold'], r['predicted_results'], r['favorite_results']), (50, True, True))
        for bad in (52, 0, 100, '55', True):
            res = self.client.patch('/api/alerts/preferences/', {'title_threshold': bad},
                                    content_type='application/json', headers=H)
            self.assertEqual(res.status_code, 400, bad)

    def test_fulltime_creates_default_alerts(self):
        m = self.match
        self.client.patch('/api/me/', {'favorite_team_id': m.home_id}, content_type='application/json', headers=H)
        self.client.patch('/api/alerts/preferences/', {'title_threshold': 5}, content_type='application/json', headers=H)
        url = f'/api/leagues/{self.lg.id}/match-predictions/'
        self.client.post(url, {'match': m.id, 'pick': 'H'}, content_type='application/json', headers=H)
        admin = {'X-Admin-Key': os.getenv('ADMIN_API_KEY', 'dev-admin-key')}
        for body in ({'kind': 'kickoff'}, {'kind': 'goal', 'team': m.home_id, 'minute': 3},
                     {'kind': 'fulltime', 'minute': 90}):
            self.client.post(f'/api/live/{m.id}/events/', body, content_type='application/json', headers=admin)
        titles = [n['title'] for n in self.client.get('/api/notifications/', headers=H).json()]
        self.assertIn('예측 적중!', titles)
        self.assertIn(f'{team_ko(m.home.name)} 승리', titles)
        self.assertEqual(sum('돌파' in x for x in titles), 1)  # Man City 는 5% 이상
        res = self.client.post(url, {'match': m.id, 'pick': 'A'}, content_type='application/json', headers=H)
        self.assertEqual(res.status_code, 400)



class PushTests(TestCase):
    def test_notification_triggers_push(self):
        from unittest import mock

        from community.models import DeviceToken, Notification
        user = AppUser.objects.create(device_id='push-device-0001')
        DeviceToken.objects.create(user=user, token='tok-1', platform='ios')
        with mock.patch('community.push.send_push') as sp, \
                self.captureOnCommitCallbacks(execute=True):
            Notification.objects.create(user=user, title='제목', body='내용')
        sp.assert_called_once_with(user, '제목', '내용')

    def test_push_noop_without_credentials(self):
        from unittest import mock

        from community.models import DeviceToken
        from community.push import send_push
        user = AppUser.objects.create(device_id='push-device-0002')
        DeviceToken.objects.create(user=user, token='tok-2')
        # 개발자 PC 의 Firebase 설정과 무관하게 '미설정' 상태로 고정
        with self.settings(FIREBASE_CREDENTIALS=''), mock.patch('community.push._ready', None):
            self.assertEqual(send_push(user, 't', 'b'), 0)

    def test_push_swallows_db_errors_and_batches(self):
        from unittest import mock

        from community import push
        from community.models import DeviceToken
        user = AppUser.objects.create(device_id='push-device-0003')
        with mock.patch('community.models.DeviceToken.objects') as qs:
            qs.filter.side_effect = RuntimeError('db down')
            self.assertEqual(push.send_push(user, 't', 'b'), 0)
        DeviceToken.objects.bulk_create([DeviceToken(user=user, token=f't{i}') for i in range(1001)])
        fake = mock.Mock(success_count=1, responses=[])
        with mock.patch('community.push._init', return_value=True), \
                mock.patch('firebase_admin.messaging.send_each_for_multicast', return_value=fake) as send:
            push.send_push(user, 't', 'b')
        self.assertEqual([len(c.args[0].tokens) for c in send.call_args_list], [500, 500, 1])
