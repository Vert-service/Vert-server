"""football-data.org v4 수집. 다른 공급사(API-Football 등)로 바꿀 때는 같은 형식의 fetch() 를 만들면 된다."""
import json
import ssl
import urllib.request
from datetime import datetime

import certifi

BASE = 'https://api.football-data.org/v4/competitions'
CODES = {'EPL': 'PL', 'LALIGA': 'PD', 'BUNDES': 'BL1', 'SERIEA': 'SA'}  # K리그는 제공하지 않음
STATUS = {'FINISHED': 'finished', 'AWARDED': 'finished', 'IN_PLAY': 'live', 'PAUSED': 'live',
          'CANCELLED': 'cancelled'}


def _get(path, key):
    req = urllib.request.Request(f'{BASE}/{path}', headers={'X-Auth-Token': key})
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(req, timeout=30, context=context) as res:
        return json.load(res)


def fetch(league_code, key):
    """{season, teams: [...], matches: [...]} 로 정리해서 돌려준다."""
    code = CODES[league_code]
    table = _get(f'{code}/standings', key)
    total = next(s for s in table['standings'] if s['type'] == 'TOTAL')
    start, end = table['season']['startDate'][:4], table['season']['endDate'][2:4]
    teams = [{
        'id': r['team']['id'], 'name': r['team']['name'], 'short_name': r['team'].get('shortName') or r['team']['name'],
        'tla': r['team'].get('tla') or '', 'position': r['position'], 'played': r['playedGames'], 'points': r['points'],
        'goals_for': r['goalsFor'], 'goals_against': r['goalsAgainst'], 'goal_diff': r['goalDifference'],
    } for r in total['table']]
    matches = []
    for m in _get(f'{code}/matches', key)['matches']:
        if not m['homeTeam'].get('id') or not m['awayTeam'].get('id'):
            continue
        score = m['score']['fullTime']
        matches.append({
            'id': m['id'], 'round': m.get('matchday') or 0, 'home': m['homeTeam']['id'], 'away': m['awayTeam']['id'],
            'kickoff': datetime.fromisoformat(m['utcDate'].replace('Z', '+00:00')),
            'status': STATUS.get(m['status'], 'scheduled'), 'home_goals': score.get('home'), 'away_goals': score.get('away'),
        })
    return {'season': f'{start}/{end}', 'teams': teams, 'matches': matches}
