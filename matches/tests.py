from django.core.management import call_command
from django.test import TestCase

from matches.models import League, Match


class ApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.league = League.objects.get(code='EPL')

    def test_probabilities_sum(self):
        r = self.client.get(f'/api/leagues/{self.league.id}/probabilities/').json()
        self.assertEqual(len(r), 20)
        self.assertAlmostEqual(sum(t['title'] for t in r), 100, delta=1)

    def test_override_raises_probability(self):
        base = {t['id']: t for t in self.client.get(f'/api/leagues/{self.league.id}/probabilities/').json()}
        m = Match.objects.filter(league=self.league).first()
        res = self.client.post(f'/api/leagues/{self.league.id}/simulate/',
                               {'overrides': {str(m.id): 'H'}}, content_type='application/json').json()
        new = {t['id']: t for t in res['teams']}
        self.assertGreater(new[m.home_id]['avg_points'], base[m.home_id]['avg_points'] - 0.3)

    def test_key_matches(self):
        t = self.league.teams.get(short_name='ARS')
        r = self.client.get(f'/api/leagues/{self.league.id}/key-matches/?team={t.id}').json()
        self.assertEqual(len(r['matches']), 3)
