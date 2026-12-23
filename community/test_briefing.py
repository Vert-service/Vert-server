from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from community import briefing
from community.models import AppUser, Notification
from matches.models import League, Match, Team


class BriefingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.lg = League.objects.create(code='BR', name='브리핑', season='2026/27', top_spots=2, relegation_spots=1)
        cls.a, cls.b = [Team.objects.create(league=cls.lg, name=n, short_name=n.upper()) for n in ('Aaa', 'Bbb')]
        cls.match = Match.objects.create(league=cls.lg, round=1, home=cls.a, away=cls.b,
                                         kickoff=timezone.now() + timedelta(minutes=30))

    def fan(self, plan='plus', **kwargs):
        return AppUser.objects.create(device_id=f'brief-{AppUser.objects.count():04d}', nickname='팬',
                                      plan=plan, favorite_team=self.a, **kwargs)

    def test_sends_once_to_paid_fans_with_alert_on(self):
        fan = self.fan()
        self.fan('free')
        self.fan(alert_favorite=False)
        self.assertEqual(briefing.send_due(), 1)
        self.assertEqual(briefing.send_due(), 0)
        notice = Notification.objects.get()
        self.assertEqual(notice.user, fan)
        self.assertIn('곧 킥오프', notice.title)
        self.assertIn('이기면', notice.body)
        self.assertLessEqual(len(notice.body), 300)

    def test_only_matches_about_to_start(self):
        self.fan()
        for minutes in (-5, 120):
            Match.objects.filter(pk=self.match.pk).update(kickoff=timezone.now() + timedelta(minutes=minutes))
            self.assertEqual(briefing.send_due(), 0)

    def test_no_eligible_fan_leaves_match_unclaimed(self):
        self.fan('free')
        self.assertEqual(briefing.send_due(), 0)
        self.match.refresh_from_db()
        self.assertIsNone(self.match.briefed_at)
        self.fan()  # 창 안에 구독해도 받는다
        self.assertEqual(briefing.send_due(), 1)

    def test_match_changed_after_listing_is_skipped(self):
        self.fan()
        for change in ({'status': 'live'}, {'played': True}, {'kickoff': timezone.now() + timedelta(hours=3)}):
            stale = Match.objects.get(pk=self.match.pk)
            Match.objects.filter(pk=stale.pk).update(**change)
            self.assertEqual(briefing.brief_match(stale), 0)
            self.assertFalse(Notification.objects.exists())
            self.assertIsNone(Match.objects.get(pk=stale.pk).briefed_at)
            Match.objects.filter(pk=stale.pk).update(status='scheduled', played=False, kickoff=stale.kickoff)

    def test_recipients_follow_teams_changed_after_listing(self):
        c = Team.objects.create(league=self.lg, name='Ccc', short_name='CCC')
        self.fan()  # Aaa 팬
        new_fan = AppUser.objects.create(device_id='brief-new-team', nickname='새팬', plan='plus', favorite_team=c)
        stale = Match.objects.get(pk=self.match.pk)
        Match.objects.filter(pk=stale.pk).update(home=c)
        self.assertEqual(briefing.brief_match(stale), 1)
        self.assertEqual(Notification.objects.get().user, new_fan)

    def test_command_and_membership_features(self):
        self.fan('pro')
        out = StringIO()
        call_command('send_briefings', stdout=out)
        self.assertIn('브리핑 1건', out.getvalue())
        tiers = self.client.get('/api/membership/', headers={'X-Device-Id': 'brief-features-1'}).json()['tiers']
        features = {t['key']: t['features'] for t in tiers}
        self.assertIn('내 팀 킥오프 전 브리핑 없음', features['free'])
        self.assertIn('내 팀 킥오프 전 브리핑', features['plus'])
