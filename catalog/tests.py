import http.client
import urllib.error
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

    def _reimport(self, clubs):
        leagues = [{'l': WD + q, 'l_en': q, 'sl': '1'} for q in ('Q9448', 'Q324867')]
        with mock.patch('catalog.wikidata.leagues', return_value=leagues), \
             mock.patch('catalog.wikidata.clubs', **clubs), mock.patch('time.sleep'):
            call_command('import_catalog', sport=['football'], verbosity=0, stderr=mock.MagicMock())

    def test_reimport_updates_clubs_and_removes_stale_links(self):
        club = Club.objects.get()
        club.players_fetched = True
        club.save()
        self._reimport({'return_value': [
            {'c': WD + 'Q9617', 'c_en': 'Arsenal', 'c_ko': '아스널', 'sl': '95', 'l': WD + 'Q324867'}]})
        updated = Club.objects.get()
        self.assertEqual((updated.id, updated.name, updated.name_en, updated.rank, updated.players_fetched),
                         (club.id, '아스널', 'Arsenal', 95, True))
        self.assertEqual([x.qid for x in updated.leagues.all()], ['Q324867'])

    def test_reimport_keeps_links_when_fetch_fails(self):
        self._reimport({'side_effect': urllib.error.URLError('down')})
        self.assertEqual([x.qid for x in Club.objects.get().leagues.all()], ['Q9448'])

    def test_truncated_player_response_is_retryable(self):
        club = Club.objects.get()
        with mock.patch('urllib.request.urlopen', side_effect=http.client.IncompleteRead(b'')):
            r = self.client.get(f'/api/catalog/clubs/{club.id}/players/')
        self.assertEqual(r.status_code, 503)
        club.refresh_from_db()
        self.assertFalse(club.players_fetched)
