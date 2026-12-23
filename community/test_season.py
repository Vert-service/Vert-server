from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db.models.signals import pre_save
from django.test import TestCase
from django.utils import timezone

from community.models import AppUser, MatchPrediction, Notification, RankingSnapshot
from community.services import notify_match_result, prob_change_line
from matches import sync
from matches.live import apply_event, pre_match_snapshot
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

    def test_sync_keeps_briefing_claim_made_while_saving(self):
        sync.apply(self.lg, feed())
        claimed = timezone.now()

        def claim(instance, **kwargs):  # 동기화가 경기를 읽은 뒤, 저장하기 직전에 브리핑이 표시된 상황
            Match.objects.filter(pk=instance.pk).update(briefed_at=claimed)

        pre_save.connect(claim, sender=Match)
        self.addCleanup(pre_save.disconnect, claim, sender=Match)
        sync.apply(League.objects.get(pk=self.lg.pk), feed())
        self.assertEqual(Match.objects.get(league=self.lg).briefed_at, claimed)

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

    def test_bad_item_and_pro_pass_issues_key(self):
        bad = self.client.post('/api/points/redeem/', {'item': ['plus_1d']}, content_type=JSON, headers=H)
        self.assertEqual(bad.status_code, 400)
        self.client.post('/api/points/redeem/', {'item': 'pro_1d'}, content_type=JSON, headers=H)
        self.assertTrue(self.client.get('/api/membership/', headers=H).json()['api_key'])

    def test_expired_pass_stops_upset_alerts(self):
        user = self.me()
        user.rules.create(league=self.lg, kind='upset_kickoff', threshold=0)
        Match.objects.filter(pk=Match.objects.filter(league=self.lg).first().pk).update(status='live', minute=1)
        self.assertEqual(self.client.post('/api/alerts/check/', headers=H).json()['created'], 0)
        AppUser.objects.filter(pk=user.pk).update(plan='plus')
        self.assertEqual(self.client.post('/api/alerts/check/', headers=H).json()['created'], 1)

    def test_cancelled_match_kept_but_not_played(self):
        sync.apply(self.lg, feed())
        match = Match.objects.get(league=self.lg)
        self.assertEqual(self.pick(match.id).status_code, 200)
        sync.apply(League.objects.get(pk=self.lg.pk), feed('cancelled'))
        self.assertEqual(self.pick(match.id).status_code, 400)
        self.assertEqual(self.client.get(self.url('fixtures/')).json(), [])
        self.assertTrue(MatchPrediction.objects.filter(match=match).exists())

    def test_halftime_is_not_playing_time(self):
        for elapsed, minute in ((10, 10), (55, 45), (70, 55), (130, 90)):
            self.assertEqual(sync._playing_minute(timezone.now() - timedelta(minutes=elapsed, seconds=1)), minute)

    def test_failed_settlement_is_retried(self):
        sync.apply(self.lg, feed())
        self.pick(Match.objects.get(league=self.lg).id)
        with self.settings(FOOTBALL_DATA_API_KEY='k'), \
                patch('matches.providers.football_data.fetch', return_value=feed('finished', (2, 0))):
            League.objects.exclude(pk=self.lg.pk).delete()
            with patch('matches.management.commands.sync_football.notify_match_result', side_effect=RuntimeError):
                call_command('sync_football', stdout=StringIO(), stderr=StringIO())
            self.assertEqual(Match.objects.get(league=self.lg).status, 'scheduled')
            call_command('sync_football', stdout=StringIO())
        self.assertTrue(MatchPrediction.objects.get().correct)

    def test_match_picks_count_in_profile_and_ranking(self):
        user = self.me()
        first, second = Match.objects.filter(league=self.lg)[:2]
        MatchPrediction.objects.create(user=user, match=first, pick='H', correct=True)
        MatchPrediction.objects.create(user=user, match=second, pick='H', correct=False)
        for row in (self.client.get('/api/me/', headers=H).json(), self.client.get('/api/leaderboard/').json()[0]):
            self.assertEqual((row['settled'], row['hits'], row['hit_rate'], row['tier']), (2, 1, 50.0, '축구 도사'))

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

    def test_prob_change_line_picks_meaningful_metric(self):
        row = lambda t, r: {'title': t, 'top': 0, 'relegation': r}
        change = ({1: row(12.3, 0), 2: row(0.2, 30.0), 3: row(0.0, 0.0)}, {1: row(8.1, 0), 2: row(0.1, 41.5), 3: row(0.0, 0.0)})
        self.assertEqual(prob_change_line(1, change), '우승 확률 12.3% → 8.1% (-4.2%p)')
        self.assertEqual(prob_change_line(2, change), '강등 확률 30.0% → 41.5% (+11.5%p)')
        self.assertEqual(prob_change_line(3, change), '')
        self.assertEqual(prob_change_line(1, None), '')
        self.assertEqual(prob_change_line(99, change), '')

    def test_favorite_result_notice_includes_prob_change(self):
        sync.apply(self.lg, feed('finished', (0, 2)))
        match = Match.objects.get(league=self.lg)
        user = self.me()
        user.favorite_team = match.home
        user.save()
        row = lambda t: {'title': t, 'top': 0, 'relegation': 0}
        change = ({match.home_id: row(20.0)}, {match.home_id: row(11.5)})
        notify_match_result(match, {match.home_id: 11.5}, change=change)
        self.assertIn('우승 확률 20.0% → 11.5% (-8.5%p)', Notification.objects.get(user=user, title__endswith='패배').body)
        Notification.objects.all().delete()
        notify_match_result(match, {match.home_id: 11.5})  # 변동 정보가 없으면 기존 형식 그대로
        self.assertNotIn('→', Notification.objects.get(user=user, title__endswith='패배').body)

    def test_live_result_compares_with_kickoff_baseline(self):
        match = Match.objects.filter(league=self.lg, played=False).first()
        self.assertIsNone(pre_match_snapshot(match))
        with patch('community.services.notify_match_result') as notify:
            apply_event(match, 'kickoff', 0)
            baseline = pre_match_snapshot(match)
            self.assertTrue(baseline and all(isinstance(t, int) for t in baseline))
            apply_event(match, 'goal', 10, match.home_id)
            apply_event(match, 'fulltime', 90)
        change = notify.call_args.kwargs['change']
        self.assertEqual(change[0], baseline)  # 종료 직전 스냅샷이 아니라 킥오프 시점
