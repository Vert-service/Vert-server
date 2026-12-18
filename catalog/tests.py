from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from catalog.models import CatalogLeague, Club

WD = 'http://www.wikidata.org/entity/'


class CatalogTests(TestCase):
    def setUp(self):
        with mock.patch('catalog.wikidata.leagues', return_value=[
                {'l': WD + 'Q9448', 'l_ko': '프리미어리그', 'l_en': 'Premier League', 'sl': '100', 'c_ko': '잉글랜드'}]), \
             mock.patch('catalog.wikidata.clubs', return_value=[
                 {'c': WD + 'Q9617', 'c_en': 'Arsenal F.C.', 'c_ko': '아스널 FC', 'sl': '90', 'l': WD + 'Q9448'}]):
            call_command('import_catalog', sport=['football'], verbosity=0)
        self.league = CatalogLeague.objects.get(qid='Q9448')

    def test_import_links_clubs_and_sim_code(self):
        self.assertEqual(self.league.sim_code, 'EPL')
        r = self.client.get(f'/api/catalog/leagues/{self.league.id}/clubs/?q=arsenal').json()
        self.assertEqual([c['name'] for c in r['results']], ['아스널 FC'])

    def test_players_fetched_once(self):
        club = Club.objects.get()
        rows = [{'p': WD + 'Q1', 'p_en': 'Player One', 'sl': '5'}]
        with mock.patch('catalog.wikidata.players', return_value=rows) as fetch:
            self.client.get(f'/api/catalog/clubs/{club.id}/players/')
            r = self.client.get(f'/api/catalog/clubs/{club.id}/players/').json()
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(r['results'][0]['name'], 'Player One')

    def test_unknown_league_404(self):
        self.assertEqual(self.client.get('/api/catalog/leagues/999999/clubs/').status_code, 404)
