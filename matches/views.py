from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from . import engine
from .models import League, Match, Team, TeamModifier

MAX_SIMS = 20000


def _int(value, name):
    """정수 변환. bool/실수/문자열 등 정수가 아니면 400."""
    if isinstance(value, bool):
        raise ValidationError({name: '정수여야 합니다'})
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError({name: '정수여야 합니다'})


@api_view(['GET'])
def health(request):
    return Response({'status': 'ok'})


@api_view(['GET'])
def league_list(request):
    return Response([
        {'id': l.id, 'code': l.code, 'name': l.name, 'season': l.season}
        for l in League.objects.all()
    ])


def _run(league, overrides, modifier_keys, n):
    teams = list(Team.objects.filter(league=league).values(
        'id', 'name', 'short_name', 'points', 'goal_diff', 'goals_for', 'attack', 'defense'))
    fixtures_qs = Match.objects.filter(league=league, played=False)
    fixtures = [{'id': m.id, 'home': m.home_id, 'away': m.away_id} for m in fixtures_qs]
    mods = {}
    for m in TeamModifier.objects.filter(league=league, key__in=modifier_keys):
        a, d = mods.get(m.team_id, (1.0, 1.0))
        mods[m.team_id] = (a * m.attack_mult, d * m.defense_mult)
    rank, pts = engine.simulate(teams, fixtures, overrides, mods, n=n)
    probs = engine.summarize(teams, rank, pts, league.champion_spots,
                             league.top_spots, league.relegation_spots)
    rows = [{**t, **probs[t['id']]} for t in teams]
    rows.sort(key=lambda r: (r['avg_rank']))
    return rows


@api_view(['GET'])
def standings(request, league_id):
    teams = Team.objects.filter(league_id=league_id).order_by('-points', '-goal_diff', '-goals_for')
    return Response([
        {'id': t.id, 'name': t.name, 'short_name': t.short_name, 'points': t.points,
         'goal_diff': t.goal_diff, 'rank': i + 1}
        for i, t in enumerate(teams)
    ])


@api_view(['GET'])
def fixtures(request, league_id):
    """남은 경기. 상대 전력으로 계산한 난이도(1~5)와 결정적 경기 TOP3 포함."""
    league = get_object_or_404(League, pk=league_id)
    team_id = request.query_params.get('team')
    qs = Match.objects.filter(league=league, played=False).select_related('home', 'away')
    if team_id:
        qs = qs.filter(Q(home_id=_int(team_id, 'team')) | Q(away_id=_int(team_id, 'team')))
    limit = _int(request.query_params.get('limit', 30), 'limit')
    if limit < 0:
        raise ValidationError({'limit': '0 이상이어야 합니다'})
    data = []
    for m in qs[:limit]:
        strength = lambda t: t.attack / t.defense
        diff = lambda opp: max(1, min(5, round(1 + (strength(opp) - 0.6) * 4)))
        data.append({
            'id': m.id, 'round': m.round,
            'home': {'id': m.home_id, 'name': m.home.name, 'short_name': m.home.short_name},
            'away': {'id': m.away_id, 'name': m.away.name, 'short_name': m.away.short_name},
            'home_difficulty': diff(m.away), 'away_difficulty': diff(m.home),
        })
    return Response(data)


@api_view(['GET'])
def probabilities(request, league_id):
    league = get_object_or_404(League, pk=league_id)
    return Response(_run(league, {}, [], 10000))


@api_view(['POST'])
def simulate(request, league_id):
    """What-If: {overrides: {matchId: 'H'|'D'|'A'}, modifiers: [key], simulations: 10000}"""
    league = get_object_or_404(League, pk=league_id)
    body = request.data
    if not isinstance(body, dict):
        raise ValidationError('JSON 객체여야 합니다')
    raw_overrides = body.get('overrides')
    if raw_overrides is None:
        raw_overrides = {}
    if not isinstance(raw_overrides, dict):
        raise ValidationError({'overrides': '객체여야 합니다'})
    overrides = {}
    for k, v in raw_overrides.items():
        if v not in ('H', 'D', 'A'):
            raise ValidationError({'overrides': f'{k}: H/D/A 중 하나여야 합니다'})
        overrides[_int(k, 'overrides')] = v
    modifiers = body.get('modifiers')
    if modifiers is None:
        modifiers = []
    if not isinstance(modifiers, list) or not all(isinstance(m, str) for m in modifiers):
        raise ValidationError({'modifiers': '문자열 배열이어야 합니다'})
    n = _int(body.get('simulations', 10000), 'simulations')
    if n < 1:
        raise ValidationError({'simulations': '1 이상이어야 합니다'})
    n = min(n, MAX_SIMS)
    rows = _run(league, overrides, modifiers, n)
    return Response({'simulations': n, 'teams': rows})


@api_view(['GET'])
def scenarios(request, league_id):
    return Response([
        {'key': m.key, 'label': m.label, 'team_id': m.team_id}
        for m in TeamModifier.objects.filter(league_id=league_id)
    ])


@api_view(['GET'])
def key_matches(request, league_id):
    """Path to Glory: 특정 팀의 가장 결정적인 3경기 (승패에 따른 우승확률 변동폭 기준)."""
    league = get_object_or_404(League, pk=league_id)
    if 'team' not in request.query_params:
        raise ValidationError({'team': '필수 항목입니다'})
    team_id = _int(request.query_params['team'], 'team')
    get_object_or_404(Team, pk=team_id, league=league)
    base = {r['id']: r for r in _run(league, {}, [], 3000)}[team_id]['title']
    qs = Match.objects.filter(league=league, played=False).filter(
        Q(home_id=team_id) | Q(away_id=team_id)).select_related('home', 'away')[:8]
    out = []
    for m in qs:
        win, lose = ('H', 'A') if m.home_id == team_id else ('A', 'H')
        w = {r['id']: r for r in _run(league, {m.id: win}, [], 2000)}[team_id]['title']
        l = {r['id']: r for r in _run(league, {m.id: lose}, [], 2000)}[team_id]['title']
        out.append({'id': m.id, 'round': m.round, 'home': m.home.name, 'away': m.away.name,
                    'swing': round(w - l, 1), 'title_if_win': w, 'title_if_lose': l})
    out.sort(key=lambda x: -x['swing'])
    return Response({'base_title': base, 'matches': out[:3]})
