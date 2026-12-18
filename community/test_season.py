from datetime import timedelta
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from community.models import AppUser, MatchPrediction, RankingSnapshot
from matches import sync
from matches.dates import KST
from matches.models import League, Match, Team

H = {'X-Device-Id': 'season-device-01'}
JSON = 'application/json'


def feed(status='scheduled', goals=(None, None)):
    team = lambda i, name, short, tla: {'id': i, 'name': name, 'short_name': short, 'tla': tla, 'position': i,
                                        'played': 10, 'points': 30 - i, 'goals_for': 20 - i, 'goals_against': 8 + i,
                                        'goal_diff': 12 - 2 * i}
    return {
        'season': '2026/27',
        'teams': [team(1, 'Arsenal FC', 'Arsenal', 'ARS'), team(2, 'Manchester City FC', 'Man City', 'MCI'),
                  team(3, 'Coventry City FC', 'Coventry City', 'COV')],
        'matches': [{'id': 900, 'round': 11, 'home': 1, 'away': 2, 'kickoff': timezone.now() + timedelta(hours=3),
                     'status': status, 'home_goals': goals[0], 'away_goals': goals[1]}],
    }


class SeasonTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.lg = League.objects.get(code='EPL')

    def url(self, path):
        return f'/api/leagues/{self.lg.id}/{path}'

    def me(self):
        self.client.get('/api/me/', headers=H)
        return AppUser.objects.get(device_id=H['X-Device-Id'])

    def pick(self, match_id):
        return self.client.post(self.url('match-predictions/'), {'match': match_id, 'pick': 'H'}, content_type=JSON, headers=H)

    def test_sync_replaces_demo_and_keeps_official_order(self):
        self.assertEqual(sync.apply(self.lg, feed()), [])
        rows = self.client.get(self.url('standings/')).json()
        self.assertEqual([r['name'] for r in rows], ['Arsenal', 'Man City', 'Coventry'])
        self.assertEqual(Team.objects.filter(league=self.lg).count(), 3)
        self.assertEqual(Match.objects.filter(league=self.lg).count(), 1)
        finished = sync.apply(League.objects.get(pk=self.lg.pk), feed('finished', (2, 0)))
        self.assertEqual(len(finished), 1)

    def test_only_next_two_days_and_free_limit(self):
        rows = self.client.get(self.url('match-predictions/'), headers=H).json()
        self.assertTrue(rows and all(r['kickoff'] for r in rows))
        last = timezone.localtime(timezone.now(), KST).date() + timedelta(days=2)
        self.assertTrue(all(r['kickoff'][:10] <= last.isoformat() for r in rows))
        later = Match.objects.filter(league=self.lg, round=5).first()
        self.assertEqual(self.pick(later.id).status_code, 400)
        for r in rows[:3]:
            self.assertEqual(self.pick(r['id']).status_code, 200)
        self.assertEqual(self.pick(rows[3]['id']).status_code, 403)
        self.assertEqual(self.pick(rows[0]['id']).status_code, 200)  # 이미 고른 경기는 바꿀 수 있다

    def test_checkin_once_and_redeem_pass(self):
        r = self.client.post('/api/points/checkin/', headers=H)
        self.assertEqual((r.json()['earned'], r.json()['points']), (50, 1050))
        self.assertEqual(self.client.post('/api/points/checkin/', headers=H).status_code, 400)
        r = self.client.post('/api/points/redeem/', {'item': 'plus_1d'}, content_type=JSON, headers=H)
        self.assertEqual(r.json()['points'], 750)
        self.assertEqual(self.client.get('/api/membership/', headers=H).json()['plan'], 'plus')
        AppUser.objects.update(plan_expires=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.client.get('/api/membership/', headers=H).json()['plan'], 'free')

    def test_redeem_rejects_without_points(self):
        r = self.client.post('/api/points/redeem/', {'item': 'pro_7d'}, content_type=JSON, headers=H)
        self.assertEqual(r.status_code, 400)

    def test_free_simulator_limit(self):
        ids = list(Match.objects.filter(league=self.lg).values_list('id', flat=True)[:4])
        r = self.client.post(self.url('simulate/'), {'overrides': {str(i): 'H' for i in ids}, 'simulations': 100},
                             content_type=JSON, headers=H)
        self.assertEqual(r.status_code, 403)

    def test_ranking_changes_at_noon(self):
        user = self.me()
        MatchPrediction.objects.create(user=user, match=Match.objects.filter(league=self.lg).first(), pick='H')
        noon = timezone.now().replace(hour=3, minute=0, second=0, microsecond=0)  # KST 12:00
        with patch('django.utils.timezone.now', return_value=noon + timedelta(minutes=1)):
            self.assertEqual(self.client.get('/api/leaderboard/').json()[0]['points'], 1000)
            AppUser.objects.update(points=2000)
            self.assertEqual(self.client.get('/api/leaderboard/').json()[0]['points'], 1000)
        with patch('django.utils.timezone.now', return_value=noon + timedelta(days=1)):
            self.assertEqual(self.client.get('/api/leaderboard/').json()[0]['points'], 2000)
        self.assertEqual(RankingSnapshot.objects.count(), 2)
