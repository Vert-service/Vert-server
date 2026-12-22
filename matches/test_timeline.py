from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db.models import F
from django.test import TestCase

from community.models import AppUser
from matches import timeline, views  # noqa: F401  (views 를 live 보다 먼저 불러야 순환 참조가 없다)
from matches.live import apply_event
from matches.models import League, Match, Team, TimelinePoint

H = {'X-Device-Id': 'timeline-device-01'}


class TimelineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.lg = League.objects.create(code='TL', name='타임', season='2026/27', top_spots=2, relegation_spots=1)
        cls.teams = [Team.objects.create(league=cls.lg, name=n, short_name=n[:3].upper()) for n in ('Aaa', 'Bbb', 'Ccc', 'Ddd')]
        a, b, c, d = cls.teams
        pairs = [(a, b), (c, d), (a, c), (b, d), (a, d), (b, c)]
        # 1~7라운드는 끝났고 8라운드는 남았다
        for r in range(1, 9):
            home, away = pairs[(r - 1) % len(pairs)]
            done = r <= 7
            Match.objects.create(league=cls.lg, round=r, home=home, away=away, played=done,
                                 status='finished' if done else 'scheduled',
                                 home_goals=2 if done else None, away_goals=0 if done else None)
            if done:
                Team.objects.filter(pk=home.pk).update(points=F('points') + 3, goal_diff=F('goal_diff') + 2,
                                                       goals_for=F('goals_for') + 2)
                Team.objects.filter(pk=away.pk).update(goal_diff=F('goal_diff') + -2)
        cls.a = a

    def get(self, team=None, headers=H, path=''):
        return self.client.get(f'/api/leagues/{self.lg.id}/timeline/{path}?team={(team or self.a).id}', headers=headers)

    def plus(self):
        self.client.get('/api/me/', headers=H)
        AppUser.objects.filter(device_id=H['X-Device-Id']).update(plan='plus')

    def test_backfill_rewinds_results_and_marks_estimates(self):
        self.assertEqual(timeline.backfill(self.lg), 7)
        points = list(TimelinePoint.objects.all())
        self.assertEqual([p.round for p in points], list(range(1, 8)))
        self.assertTrue(all(p.estimated for p in points))
        # 마지막 라운드까지 되돌리면 지금 상태와 같다
        self.assertEqual(points[-1].data, timeline._snapshot(self.lg))
        self.assertNotEqual(points[0].data, points[-1].data)
        # 팀 승점은 바꾸지 않는다
        self.assertEqual(Team.objects.get(pk=self.a.pk).points, 12)

    def test_record_is_not_overwritten_by_backfill(self):
        real = timeline.record(self.lg)
        self.assertEqual((real.round, real.estimated), (7, False))
        self.assertEqual(timeline.backfill(self.lg), 6)
        self.assertFalse(TimelinePoint.objects.get(round=7).estimated)

    def test_command_backfills(self):
        out = StringIO()
        call_command('backfill_timeline', 'TL', stdout=out)
        self.assertIn('TL: 7개', out.getvalue())

    def test_free_sees_recent_rounds_and_plus_sees_all(self):
        timeline.backfill(self.lg)
        d = self.get().json()
        self.assertEqual(([p['round'] for p in d['points']], d['locked']), ([3, 4, 5, 6, 7], 2))
        self.plus()
        d = self.get().json()
        self.assertEqual((len(d['points']), d['locked']), (7, 0))
        first = d['points'][0]
        self.assertEqual(first['results'][0]['outcome'], 'W')
        self.assertIn('2-0 승리', first['commentary'])
        self.assertIn('확률', d['points'][1]['commentary'])

    def test_validation_and_features(self):
        self.assertEqual(self.client.get(f'/api/leagues/{self.lg.id}/timeline/').status_code, 400)
        self.assertEqual(self.client.get(f'/api/leagues/{self.lg.id}/timeline/?team=999999').status_code, 404)
        tiers = {t['key']: t['features'] for t in self.client.get('/api/membership/', headers=H).json()['tiers']}
        self.assertIn('확률 타임라인 최근 5라운드', tiers['free'])
        self.assertIn('확률 타임라인 시즌 전체', tiers['pro'])

    def test_ai_commentary_is_cached_and_locked_rounds_hidden(self):
        timeline.backfill(self.lg)
        self.assertEqual(self.get(path='1/commentary/').status_code, 404)  # 무료는 잠긴 라운드
        with patch('matches.ai.rewrite', return_value='다듬은 해설') as rewrite:
            for _ in range(2):
                self.assertEqual(self.get(path='7/commentary/').json(), {'round': 7, 'commentary': '다듬은 해설', 'ai': True})
        rewrite.assert_called_once()

    def test_ai_failure_falls_back_to_rule_text(self):
        timeline.backfill(self.lg)
        with patch('matches.ai.rewrite', return_value=None):
            d = self.get(path='7/commentary/').json()
        self.assertFalse(d['ai'])
        self.assertTrue(d['commentary'])

    def test_live_fulltime_records_and_survives_failure(self):
        match = Match.objects.get(league=self.lg, round=8)
        apply_event(match, 'fulltime', 90)
        self.assertEqual(TimelinePoint.objects.get().round, 8)
        TimelinePoint.objects.all().delete()
        with patch('matches.timeline.record', side_effect=RuntimeError):
            timeline.record_safely(self.lg)  # 예외를 삼킨다

    def test_fulltime_without_stored_score_counts_as_goalless_draw(self):
        Match.objects.filter(league=self.lg, round=7).update(home_goals=None, away_goals=None)
        Team.objects.filter(league=self.lg).update(points=0, goal_diff=0, goals_for=0)
        match = Match.objects.get(league=self.lg, round=7)
        Team.objects.filter(pk__in=(match.home_id, match.away_id)).update(points=1)
        with patch('matches.timeline._probs', side_effect=lambda lg, teams, fixtures, live=None: {
                str(t['id']): t['points'] for t in teams}):
            data = timeline._snapshot(self.lg, upto=6)
        self.assertEqual(data[str(match.home_id)], 0)  # 무승부 승점을 되돌렸다
        team = match.home
        timeline.record(self.lg)
        result = timeline.team_points(self.lg, team)[-1]['results'][0]
        self.assertEqual((result['outcome'], result['goals_for']), ('D', 0))

    def test_live_state_applies_to_current_snapshot_only(self):
        Match.objects.filter(league=self.lg, round=8).update(status='live', home_goals=3, away_goals=0, minute=80)
        with patch('matches.engine.simulate', wraps=timeline.engine.simulate) as simulate:
            timeline._snapshot(self.lg)
            self.assertEqual(list(simulate.call_args.kwargs['live'].values()), [(3, 0, 10 / 90, 1.0, 1.0)])
            timeline._snapshot(self.lg, upto=5)
            self.assertEqual(simulate.call_args.kwargs['live'], {})

    def test_backfill_keeps_real_value_written_while_computing(self):
        real = {'1': {'title': 1, 'top': 1, 'relegation': 1}}

        def racing(league, upto=None):
            if upto == 3:  # 계산하는 사이에 record 가 실제 값을 남긴 상황
                TimelinePoint.objects.create(league=league, season=league.season, round=3, data=real)
            return {}

        with patch('matches.timeline._snapshot', side_effect=racing):
            self.assertEqual(timeline.backfill(self.lg), 6)
        point = TimelinePoint.objects.get(round=3)
        self.assertEqual((point.data, point.estimated), (real, False))

    def test_ai_commentary_from_outdated_draft_is_discarded(self):
        timeline.backfill(self.lg)

        def racing(draft):  # AI 호출 중에 결과가 정정된 상황
            Match.objects.filter(league=self.lg, round=7).update(home_goals=5)
            return '옛 해설'

        with patch('matches.ai.rewrite', side_effect=racing):
            d = self.get(path='7/commentary/').json()
        self.assertFalse(d['ai'])
        self.assertIn('5', d['commentary'])
        self.assertEqual(TimelinePoint.objects.get(round=7).ai_text, {})
