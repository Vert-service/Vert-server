from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from community.models import AlertRule, AppUser, Notification
from community.services import evaluate_prob_rules, fire_prob_rule, league_rows, notify_match_result
from matches.models import League, Match, Team

H = {'X-Device-Id': 'prob-device-0001'}
JSON = 'application/json'


def rows(team, **values):
    return {team.id: {'title': 10.0, 'top': 50.0, 'relegation': 5.0, **values}}


class ProbAlertTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.lg = League.objects.get(code='EPL')
        cls.team = Team.objects.filter(league=cls.lg).first()

    def user(self):
        self.client.get('/api/me/', headers=H)
        return AppUser.objects.get(device_id=H['X-Device-Id'])

    def add(self, kind='prob_title_under', threshold=10, **over):
        body = {'league': self.lg.id, 'team': self.team.id, 'kind': kind, 'threshold': threshold, **over}
        return self.client.post('/api/alerts/rules/', body, content_type=JSON, headers=H)

    def test_create_rule_lists_it_and_validates(self):
        r = self.add()
        self.assertEqual(r.status_code, 200)
        listed = r.json()
        self.assertEqual((listed[0]['kind'], listed[0]['threshold']), ('prob_title_under', 10.0))
        self.assertEqual(listed[0]['team'], self.team.name)
        other = League.objects.exclude(pk=self.lg.pk).first()
        for over in ({'threshold': 0}, {'threshold': 100}, {'threshold': 5.5}, {'threshold': True}, {'team': 999999},
                     {'league': 999999}, {'team': None}):
            self.assertIn(self.add(**over).status_code, (400, 404), over)
        if other:
            self.assertEqual(self.add(league=other.id).status_code, 404)  # 다른 리그의 팀
        self.assertEqual(AlertRule.objects.count(), 1)

    def test_limit_by_plan(self):
        self.assertEqual(self.add().status_code, 200)
        self.assertEqual(self.add('prob_top_over', 80).status_code, 403)
        AppUser.objects.filter(device_id=H['X-Device-Id']).update(plan='plus')
        self.assertEqual(self.add('prob_top_over', 80).status_code, 200)
        self.assertEqual(AlertRule.objects.count(), 2)

    def test_rule_started_while_met_is_silent_then_fires_on_new_crossing(self):
        user = self.user()
        AppUser.objects.filter(pk=user.pk).update(plan='pro')
        # 이미 이 상태에서 만들면 조용히 시작한다 (현재 우승 확률이 100% 이하이므로 under 99 는 이미 충족)
        self.assertEqual(self.add('prob_title_under', 99).status_code, 200)
        rule = AlertRule.objects.get()
        self.assertEqual(rule.last_fired_key, 'on')
        self.assertEqual(evaluate_prob_rules(self.lg, rows(self.team, title=5.0)), [])
        # 조건이 풀렸다가
        rule.threshold = 4.0
        rule.save()
        self.assertEqual(evaluate_prob_rules(self.lg, rows(self.team, title=5.0)), [])
        # 다시 만족하면 한 번만 알린다
        made = evaluate_prob_rules(self.lg, rows(self.team, title=3.0))
        self.assertEqual(len(made), 1)
        self.assertIn('우승 확률 4% 이하', made[0].title)
        self.assertIn('3.0%', made[0].body)
        self.assertEqual(evaluate_prob_rules(self.lg, rows(self.team, title=2.0)), [])

    def test_over_directions_and_metrics(self):
        user = self.user()
        AppUser.objects.filter(pk=user.pk).update(plan='pro')
        for kind, thr in (('prob_top_over', 60), ('prob_rel_over', 20), ('prob_rel_under', 1)):
            self.add(kind, thr)
        AlertRule.objects.update(last_fired_key='')
        made = evaluate_prob_rules(self.lg, rows(self.team, top=65.0, relegation=25.0))
        titles = sorted(n.title for n in made)
        self.assertEqual(len(made), 2)  # relegation_under 1 은 25% 라 조건 밖
        self.assertTrue(any('4강 확률 60% 이상' in t for t in titles))
        self.assertTrue(any('강등 확률 20% 이상' in t for t in titles))

    def test_expired_plan_evaluates_only_current_limit(self):
        user = self.user()
        AppUser.objects.filter(pk=user.pk).update(plan='plus')
        for thr in (20, 30, 40):
            self.add('prob_title_over', thr)
        AppUser.objects.filter(pk=user.pk).update(plan='free')  # 한도 1개
        AlertRule.objects.update(last_fired_key='')
        made = evaluate_prob_rules(self.lg, rows(self.team, title=90.0))
        self.assertEqual(len(made), 1)
        self.assertEqual(AlertRule.objects.count(), 3)  # 저장된 규칙은 그대로

    def test_match_result_triggers_rules_and_survives_failures(self):
        user = self.user()
        AppUser.objects.filter(pk=user.pk).update(plan='pro')
        self.add('prob_title_over', 50)
        AlertRule.objects.update(last_fired_key='')
        match = Match.objects.filter(league=self.lg).first()
        match.home_goals, match.away_goals = 1, 0
        notify_match_result(match, {self.team.id: 60.0}, rows=rows(self.team, title=60.0))
        self.assertEqual(Notification.objects.filter(user=user, title__contains='우승 확률 50% 이상').count(), 1)
        AlertRule.objects.update(last_fired_key='')
        with patch('community.services.evaluate_prob_rules', side_effect=RuntimeError):
            notify_match_result(match, {self.team.id: 60.0}, rows=rows(self.team, title=60.0))  # 예외를 삼킨다

    def test_manual_check_evaluates_rules(self):
        user = self.user()
        AppUser.objects.filter(pk=user.pk).update(plan='pro')
        self.add('prob_rel_under', 99)  # 현재 강등 확률 ≤ 99 이므로 조용히 시작
        AlertRule.objects.update(last_fired_key='')
        r = self.client.post('/api/alerts/check/', headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['created'], 1)
        self.assertEqual(self.client.post('/api/alerts/check/', headers=H).json()['created'], 0)

    def test_membership_lists_prob_alert_feature(self):
        tiers = {t['key']: t['features'] for t in self.client.get('/api/membership/', headers=H).json()['tiers']}
        self.assertIn('확률 조건 알림 1개', tiers['free'])
        self.assertIn('확률 조건 알림 20개', tiers['pro'])

    def test_stale_evaluator_does_not_notify_twice(self):
        self.add('prob_title_over', 50)
        AlertRule.objects.update(last_fired_key='')
        first, stale = AlertRule.objects.get(), AlertRule.objects.get()  # 두 평가가 같은 상태를 읽은 상황
        row = rows(self.team, title=60.0)[self.team.id]
        self.assertIsNotNone(fire_prob_rule(first, row))
        self.assertIsNone(fire_prob_rule(stale, row))
        self.assertEqual(Notification.objects.count(), 1)

    def test_claim_is_rolled_back_when_notification_fails(self):
        self.add('prob_title_over', 50)
        AlertRule.objects.update(last_fired_key='')
        with patch('community.services.Notification.objects.create', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                fire_prob_rule(AlertRule.objects.get(), rows(self.team, title=60.0)[self.team.id])
        self.assertEqual(AlertRule.objects.get().last_fired_key, '')  # 다음 평가에서 다시 알릴 수 있다

    def test_rejects_full_quota_before_simulating(self):
        self.assertEqual(self.add().status_code, 200)
        with patch('community.services.league_rows') as sim:
            self.assertEqual(self.add('prob_top_over', 80).status_code, 403)
        sim.assert_not_called()

    def test_stale_unmet_evaluation_does_not_rearm(self):
        self.add('prob_title_over', 50)
        AlertRule.objects.update(last_fired_key='')
        stale = AlertRule.objects.get()  # 더 오래된 평가가 '' 를 읽고 멈춰 있는 상황
        high = rows(self.team, title=60.0)[self.team.id]
        self.assertIsNotNone(fire_prob_rule(AlertRule.objects.get(), high))
        self.assertIsNone(fire_prob_rule(stale, rows(self.team, title=10.0)[self.team.id]))
        self.assertEqual(AlertRule.objects.get().last_fired_key, 'on')
        self.assertIsNone(fire_prob_rule(AlertRule.objects.get(), high))
        self.assertEqual(Notification.objects.count(), 1)

