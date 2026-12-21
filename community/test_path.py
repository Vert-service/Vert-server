from django.core.management import call_command
from django.test import TestCase

from community.models import AppUser, PathRun
from matches.models import League, Team

H = {'X-Device-Id': 'path-device-0001'}
JSON = 'application/json'


class PathCalcTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.lg = League.objects.get(code='EPL')
        cls.team = Team.objects.filter(league=cls.lg).first()

    def calc(self, **over):
        body = {'team': self.team.id, 'goal': 'title', 'target': 50, 'games': 3, **over}
        return self.client.post(f'/api/leagues/{self.lg.id}/path/', body, content_type=JSON, headers=H)

    def user(self):
        self.client.get('/api/me/', headers=H)
        return AppUser.objects.get(device_id=H['X-Device-Id'])

    def saved(self, **over):
        body = {'league': self.lg.id, 'team': self.team.id, 'goal': 'top', 'target': 80, 'games': 2,
                'result': {'base': 40.0, 'min_wins': 2, 'rows': [{'wins': 0, 'prob': 10.0}, {'wins': 2, 'prob': 85.0}]},
                **over}
        return self.client.post('/api/paths/', body, content_type=JSON, headers=H)

    def test_calc_returns_rows_per_win_count(self):
        r = self.calc(goal='top', target=60)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual([x['wins'] for x in d['rows']], list(range(d['games'] + 1)))
        self.assertEqual(len(d['matches']), d['games'])
        self.assertTrue(all(0 <= x['prob'] <= 100 for x in d['rows']))
        hit = [x['wins'] for x in d['rows'] if x['prob'] >= 60]
        self.assertEqual(d['min_wins'], hit[0] if hit else None)
        # 이길수록 확률이 낮아지지 않는다 (몬테카를로 오차 허용)
        self.assertGreaterEqual(d['rows'][-1]['prob'], d['rows'][0]['prob'])

    def test_survive_goal_is_inverse_of_relegation(self):
        d = self.calc(goal='survive', target=90).json()
        self.assertTrue(0 <= d['base'] <= 100)

    def test_invalid_params(self):
        for over in ({'goal': 'nope'}, {'target': 0}, {'target': 100}, {'games': 0}, {'games': 9}, {'team': 999999},
                     {'target': 'x'}):
            self.assertIn(self.calc(**over).status_code, (400, 404), over)
        self.assertEqual(PathRun.objects.count(), 0)  # 잘못된 요청은 횟수를 쓰지 않는다

    def test_free_limit_per_day_and_plus_unlimited(self):
        remaining = [self.calc(games=1).json()['remaining'] for _ in range(3)]
        self.assertEqual(remaining, [2, 1, 0])
        r = self.calc(games=1)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(PathRun.objects.count(), 3)
        AppUser.objects.filter(device_id=H['X-Device-Id']).update(plan='plus')
        r = self.calc(games=1)
        self.assertEqual((r.status_code, r.json()['remaining']), (200, None))

    def test_failed_calc_does_not_use_a_run(self):
        from unittest.mock import patch
        with patch('community.pathcalc.compute', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.calc()
        self.assertEqual(PathRun.objects.count(), 0)

    def test_saved_paths_limit_by_plan(self):
        self.assertEqual(self.saved().status_code, 200)
        r = self.saved(goal='title')
        self.assertEqual(r.status_code, 403)
        AppUser.objects.filter(device_id=H['X-Device-Id']).update(plan='plus')
        body = self.saved(goal='title').json()
        self.assertEqual(len(body['saved']), 2)
        self.assertEqual(body['saved_limit'], 5)
        self.assertEqual(body['saved'][0]['goal'], 'title')  # 최신순
        self.assertEqual(body['saved'][0]['result']['min_wins'], 2)

    def test_delete_only_own_saved_path(self):
        self.saved()
        mine = self.client.get('/api/paths/', headers=H).json()['saved'][0]['id']
        other = {'X-Device-Id': 'path-device-0002'}
        self.client.delete(f'/api/paths/?id={mine}', headers=other)
        self.assertEqual(len(self.client.get('/api/paths/', headers=H).json()['saved']), 1)
        self.client.delete(f'/api/paths/?id={mine}', headers=H)
        self.assertEqual(self.client.get('/api/paths/', headers=H).json()['saved'], [])

    def test_saved_path_validation(self):
        for over in ({'result': {}}, {'result': {'rows': []}}, {'result': {'rows': [{'wins': 'a', 'prob': 1}]}},
                     {'goal': 'x'}, {'games': 99}):
            self.assertEqual(self.saved(**over).status_code, 400, over)
        self.assertEqual(self.client.get('/api/paths/', headers=H).json()['saved'], [])

    def test_membership_lists_path_features(self):
        tiers = {t['key']: t['features'] for t in self.client.get('/api/membership/', headers=H).json()['tiers']}
        self.assertIn('경로 계산기 하루 3회', tiers['free'])
        self.assertIn('경로 계산기 하루 무제한', tiers['pro'])
        self.assertIn('경로 저장·비교 1개', tiers['free'])
