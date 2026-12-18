import os
import re

from django.core.management import call_command
from django.test import TestCase

from matches.models import League, Match, Team


class ApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.league = League.objects.get(code='EPL')

    def test_probabilities_sum(self):
        r = self.client.get(f'/api/leagues/{self.league.id}/probabilities/').json()
        self.assertEqual(len(r), 20)
        self.assertAlmostEqual(sum(t['title'] for t in r), 100, delta=1)

    def test_override_forces_home_win_points(self):
        # 경기 1개만 남기고 홈 승을 강제 → 홈팀 평균 승점은 현재 승점 + 3 으로 정확히 일치
        m = Match.objects.filter(league=self.league).first()
        Match.objects.filter(league=self.league).exclude(pk=m.id).delete()
        home = Team.objects.get(pk=m.home_id)
        res = self.client.post(f'/api/leagues/{self.league.id}/simulate/',
                               {'overrides': {str(m.id): 'H'}, 'simulations': 200},
                               content_type='application/json').json()
        row = next(t for t in res['teams'] if t['id'] == home.id)
        self.assertEqual(row['avg_points'], home.points + 3)

    def test_invalid_simulations_rejected(self):
        url = f'/api/leagues/{self.league.id}/simulate/'
        for bad in (0, -5, 'abc', None, True):
            r = self.client.post(url, {'simulations': bad}, content_type='application/json')
            self.assertEqual(r.status_code, 400, bad)

    def test_invalid_body_rejected(self):
        url = f'/api/leagues/{self.league.id}/simulate/'
        for body in ({'overrides': []}, {'overrides': {'x': 'H'}}, {'overrides': {'1': 'Z'}},
                     {'modifiers': 'a'}, {'modifiers': [1]}):
            r = self.client.post(url, body, content_type='application/json')
            self.assertEqual(r.status_code, 400, body)
        r = self.client.post(url, [1, 2], content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_fixtures_params_validated(self):
        base = f'/api/leagues/{self.league.id}/fixtures/'
        self.assertEqual(self.client.get(base + '?limit=-1').status_code, 400)
        self.assertEqual(self.client.get(base + '?limit=abc').status_code, 400)
        self.assertEqual(self.client.get(base + '?team=abc').status_code, 400)
        self.assertEqual(len(self.client.get(base + '?limit=0').json()), 0)

    def test_unknown_league_404(self):
        for path in ('probabilities/', 'fixtures/', 'key-matches/?team=1'):
            self.assertEqual(self.client.get(f'/api/leagues/999999/{path}').status_code, 404, path)
        r = self.client.post('/api/leagues/999999/simulate/', {}, content_type='application/json')
        self.assertEqual(r.status_code, 404)

    def test_key_matches_validation(self):
        base = f'/api/leagues/{self.league.id}/key-matches/'
        self.assertEqual(self.client.get(base).status_code, 400)
        self.assertEqual(self.client.get(base + '?team=abc').status_code, 400)
        other = League.objects.exclude(pk=self.league.id).first()
        if other is None:
            other = League.objects.create(code='X', name='x', season='1')
        foreign = Team.objects.create(league=other, name='F', short_name='FFF')
        self.assertEqual(self.client.get(base + f'?team={foreign.id}').status_code, 404)

    def test_simulate_without_changes_equals_baseline(self):
        base = self.client.get(f'/api/leagues/{self.league.id}/probabilities/').json()
        res = self.client.post(f'/api/leagues/{self.league.id}/simulate/', {},
                               content_type='application/json').json()
        self.assertEqual(res['teams'], base)

    def test_scenario_does_not_disturb_unrelated_teams(self):
        base = {t['id']: t for t in self.client.get(f'/api/leagues/{self.league.id}/probabilities/').json()}
        res = self.client.post(f'/api/leagues/{self.league.id}/simulate/',
                               {'modifiers': ['mci_key_injury']}, content_type='application/json').json()
        new = {t['id']: t for t in res['teams']}
        mci = self.league.teams.get(short_name='MCI')
        involved = {mci.id}
        for m in Match.objects.filter(league=self.league, played=False):
            if mci.id in (m.home_id, m.away_id):
                involved |= {m.home_id, m.away_id}
        unrelated = set(base) - involved
        self.assertTrue(unrelated)
        for tid in unrelated:
            self.assertEqual(new[tid]['avg_points'], base[tid]['avg_points'])
        self.assertLess(new[mci.id]['avg_points'], base[mci.id]['avg_points'])

    def test_key_matches(self):
        t = self.league.teams.get(short_name='ARS')
        r = self.client.get(f'/api/leagues/{self.league.id}/key-matches/?team={t.id}').json()
        self.assertEqual(len(r['matches']), 3)


class LiveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.league = League.objects.get(code='EPL')

    def post(self, mid, **body):
        return self.client.post(f'/api/live/{mid}/events/', body, content_type='application/json',
                                headers={'X-Admin-Key': os.getenv('ADMIN_API_KEY', 'dev-admin-key')})

    def test_admin_key_required(self):
        m = Match.objects.filter(league=self.league).first()
        r = self.client.post(f'/api/live/{m.id}/events/', {'kind': 'kickoff'}, content_type='application/json')
        self.assertEqual(r.status_code, 403)

    def test_live_flow(self):
        m = Match.objects.filter(league=self.league).first()
        self.assertEqual(self.post(m.id, kind='kickoff').status_code, 200)
        r = self.post(m.id, kind='goal', team=m.home_id, minute=12).json()
        self.assertIn('득점', r['briefing'])
        self.post(m.id, kind='red', team=m.away_id, minute=30)
        self.post(m.id, kind='fulltime', minute=90)
        m.refresh_from_db()
        self.assertTrue(m.played)
        data = self.client.get(f'/api/leagues/{self.league.id}/live/').json()
        self.assertEqual(len(data['timeline']), 4)
        self.assertTrue(data['briefing'])


class TeamNameTests(TestCase):
    def test_every_seeded_team_has_korean_name(self):
        call_command('seed_demo', verbosity=0)
        league = League.objects.get(code='EPL')
        rows = self.client.get(f'/api/leagues/{league.id}/probabilities/').json()
        self.assertTrue(all(re.search('[가-힣]', r['name_ko']) for r in rows))
        arsenal = next(r for r in rows if r['name'] == 'Arsenal')
        self.assertEqual(arsenal['name_ko'], '아스널')
