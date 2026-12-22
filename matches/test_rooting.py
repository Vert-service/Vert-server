from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from matches import rooting
from matches.models import League, Match, Team


class RootingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.lg = League.objects.create(code='RT', name='응원', season='2026/27', top_spots=2, relegation_spots=1)
        # 내 팀(Aaa)과 Bbb 가 선두를 다툰다
        cls.me, cls.rival, cls.c, cls.d = [
            Team.objects.create(league=cls.lg, name=n, short_name=n.upper(), points=p)
            for n, p in (('Aaa', 30), ('Bbb', 30), ('Ccc', 10), ('Ddd', 10))]
        soon = timezone.now() + timedelta(days=1)

        def match(round_, home, away, days=0):
            return Match.objects.create(league=cls.lg, round=round_, home=home, away=away,
                                        kickoff=soon + timedelta(days=days))

        cls.mine = match(1, cls.me, cls.d)
        cls.other = match(1, cls.rival, cls.c)
        match(1, cls.c, cls.d, days=30)  # 뒤로 밀린 경기
        match(2, cls.d, cls.rival, days=7)

    def setUp(self):
        cache.clear()

    def get(self, query):
        return self.client.get(f'/api/leagues/{self.lg.id}/rooting/{query}')

    def test_cheer_against_rival_in_next_round_only(self):
        d = self.get(f'?team={self.me.id}').json()
        self.assertEqual((d['metric'], d['label']), ('title', '우승'))
        self.assertEqual([m['id'] for m in d['matches']], [self.other.id])
        self.assertEqual(d['matches'][0]['cheer'], 'A')  # 라이벌이 지는 쪽
        self.assertGreater(d['matches'][0]['delta'], 0)
        self.assertGreater(d['matches'][0]['swing'], 0)

    def test_base_matches_probability_screen(self):
        rows = self.client.get(f'/api/leagues/{self.lg.id}/probabilities/').json()
        mine = next(r for r in rows if r['id'] == self.me.id)
        self.assertEqual(self.get(f'?team={self.me.id}').json()['base'], mine['title'])

    def test_focus_metric_follows_table_position(self):
        row = lambda title, top, rel: {'title': title, 'top': top, 'relegation': rel}
        self.assertEqual(rooting.focus_metric(row(40, 90, 0)), 'title')
        self.assertEqual(rooting.focus_metric(row(1, 40, 0)), 'top')
        self.assertEqual(rooting.focus_metric(row(0, 0, 60)), 'relegation')

    def test_new_result_is_not_served_from_cache(self):
        before = self.get(f'?team={self.me.id}').json()['base']
        Team.objects.filter(pk=self.me.pk).update(points=60)
        self.assertGreater(self.get(f'?team={self.me.id}').json()['base'], before)

    def test_validation_and_season_end(self):
        self.assertEqual(self.get('').status_code, 400)
        self.assertEqual(self.get('?team=999999').status_code, 404)
        Match.objects.filter(league=self.lg).update(played=True, status='finished')
        self.assertEqual(self.get(f'?team={self.me.id}').json()['matches'], [])
