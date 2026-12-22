"""응원 가이드: 내 팀 경기가 아닌 다음 라운드 경기에서 어느 결과가 내 팀에 유리한지 계산한다."""
import hashlib
from datetime import timedelta

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from . import engine
from .models import Match, Team
from .names import team_ko

# 확률 화면(views.probabilities)과 횟수·시드를 맞춰야 내 팀 카드의 확률과 기준값이 같다.
# 시드를 고정하면 경기별 난수가 같아, 결과를 지정한 경기의 영향만 남는다.
SIMS = 10000
SEED = 7
MIN_SWING = 0.1
CACHE_SECONDS = 300
LABELS = {'title': '우승', 'top': '4강', 'relegation': '강등'}


def focus_metric(row):
    """그 팀에게 지금 가장 의미 있는 지표."""
    if row['title'] >= 5:
        return 'title'
    if row['top'] >= 5:
        return 'top'
    if row['relegation'] >= 1:
        return 'relegation'
    return 'top' if row['top'] >= row['title'] else 'title'


def next_matches(league, now=None):
    """가장 먼저 열릴 경기와 같은 라운드의 예정 경기 (뒤로 밀린 경기는 뺀다)."""
    now = now or timezone.now()
    scheduled = Match.objects.filter(league=league, played=False, status='scheduled')
    upcoming = scheduled.filter(Q(kickoff__isnull=True) | Q(kickoff__gte=now))
    first = upcoming.filter(kickoff__isnull=False).order_by('kickoff', 'id').first() or upcoming.order_by('round').first()
    if first is None:
        return []
    qs = upcoming.filter(round=first.round)
    if first.kickoff:
        qs = qs.filter(Q(kickoff__isnull=True) | Q(kickoff__lte=first.kickoff + timedelta(days=7)))
    return list(qs.select_related('home', 'away').order_by('kickoff', 'id'))


def _compute(league, team, matches, teams, open_matches):
    fixtures = [{'id': m.id, 'home': m.home_id, 'away': m.away_id} for m in open_matches]
    live = {m.id: (m.home_goals or 0, m.away_goals or 0, max(0.0, (90 - m.minute) / 90), m.home_mult, m.away_mult)
            for m in open_matches if m.status == 'live'}

    def row(overrides):
        rank, pts = engine.simulate(teams, fixtures, overrides, {}, n=SIMS, seed=SEED, live=live)
        return engine.summarize(teams, rank, pts, league.champion_spots, league.top_spots,
                                league.relegation_spots)[team.id]

    base_row = row({})
    metric = focus_metric(base_row)
    base, sign = base_row[metric], -1 if metric == 'relegation' else 1  # 강등은 낮을수록 좋다
    out = []
    for m in matches:
        if team.id in (m.home_id, m.away_id):
            continue
        values = {pick: row({m.id: pick})[metric] for pick in ('H', 'D', 'A')}
        best = max(values, key=lambda p: sign * values[p])
        swing = round(sign * values[best] - min(sign * v for v in values.values()), 1)
        if swing < MIN_SWING:
            continue
        home, away = team_ko(m.home.name), team_ko(m.away.name)
        out.append({'id': m.id, 'round': m.round, 'kickoff': m.kickoff.isoformat() if m.kickoff else None,
                    'home_ko': home, 'away_ko': away, 'cheer': best,
                    'cheer_ko': {'H': home, 'D': '무승부', 'A': away}[best],
                    'value': values[best], 'delta': round(values[best] - base, 1), 'swing': swing})
    out.sort(key=lambda x: -x['swing'])
    return {'team': team.id, 'metric': metric, 'label': LABELS[metric], 'base': base, 'matches': out}


def _cache_key(league, team, matches, teams, open_matches):
    """계산과 응답에 쓰는 값이 하나라도 바뀌면 다른 키가 된다."""
    state = (
        (league.champion_spots, league.top_spots, league.relegation_spots),
        teams,
        [(m.id, m.home_id, m.away_id, m.status, m.home_goals, m.away_goals, m.minute, m.home_mult, m.away_mult)
         for m in open_matches],
        [(m.id, m.round, m.kickoff, m.home.name, m.away.name) for m in matches],
    )
    return f'rooting:{league.id}:{team.id}:{hashlib.sha256(repr(state).encode()).hexdigest()}'


def guide(league, team):
    matches = next_matches(league)
    # 키를 만든 값과 계산에 쓰는 값이 어긋나지 않게 한 번만 읽는다
    teams = list(Team.objects.filter(league=league).order_by('id').values(
        'id', 'points', 'goal_diff', 'goals_for', 'attack', 'defense'))
    open_matches = list(Match.objects.filter(league=league, played=False).exclude(status='cancelled')
                        .order_by('round', 'id'))
    key = _cache_key(league, team, matches, teams, open_matches)
    result = cache.get(key)
    if result is None:
        result = _compute(league, team, matches, teams, open_matches)
        cache.set(key, result, CACHE_SECONDS)
    return result
