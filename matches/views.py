from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from . import engine
from .models import League, Match, Team, TeamModifier
from .names import team_ko

MAX_SIMS = 20000
SIM_SEED = 7  # 기준 확률과 What-If 결과의 차이에 난수 오차가 섞이지 않도록 고정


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
        {'id': l.id, 'code': l.code, 'name': l.name, 'season': l.season,
         'synced_at': l.synced_at.isoformat() if l.synced_at else None}
        for l in League.objects.all()
    ])


def _run(league, overrides, modifier_keys, n, seed=None, team_params=None):
    teams = list(Team.objects.filter(league=league).values(
        'id', 'name', 'short_name', 'points', 'goal_diff', 'goals_for', 'attack', 'defense'))
    fixtures_qs = Match.objects.filter(league=league, played=False).exclude(status='cancelled')
    fixtures = [{'id': m.id, 'home': m.home_id, 'away': m.away_id} for m in fixtures_qs]
    for t in teams:
        if team_params and t['id'] in team_params:
            t['attack'] = team_params[t['id']].get('attack', t['attack'])
            t['defense'] = team_params[t['id']].get('defense', t['defense'])
    live = {m.id: (m.home_goals or 0, m.away_goals or 0, max(0.0, (90 - m.minute) / 90), m.home_mult, m.away_mult)
            for m in fixtures_qs if m.status == 'live'}
    mods = {}
    for m in TeamModifier.objects.filter(league=league, key__in=modifier_keys):
        a, d = mods.get(m.team_id, (1.0, 1.0))
        mods[m.team_id] = (a * m.attack_mult, d * m.defense_mult)
    rank, pts = engine.simulate(teams, fixtures, overrides, mods, n=n, seed=seed, live=live)
    probs = engine.summarize(teams, rank, pts, league.champion_spots,
                             league.top_spots, league.relegation_spots)
    rows = [{**t, 'name_ko': team_ko(t['name']), **probs[t['id']]} for t in teams]
    rows.sort(key=lambda r: (r['avg_rank']))
    return rows


@api_view(['GET'])
def standings(request, league_id):
    teams = Team.objects.filter(league_id=league_id).order_by(
        F('position').asc(nulls_last=True), '-points', '-goal_diff', '-goals_for')
    return Response([
        {'id': t.id, 'name': t.name, 'name_ko': team_ko(t.name), 'short_name': t.short_name, 'points': t.points,
         'goal_diff': t.goal_diff, 'played': t.played, 'goals_for': t.goals_for, 'rank': i + 1}
        for i, t in enumerate(teams)
    ])


@api_view(['GET'])
def fixtures(request, league_id):
    """남은 경기. 상대 전력으로 계산한 난이도(1~5)와 결정적 경기 TOP3 포함."""
    league = get_object_or_404(League, pk=league_id)
    team_id = request.query_params.get('team')
    qs = Match.objects.filter(league=league, played=False).exclude(status='cancelled').select_related('home', 'away')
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
            'home': {'id': m.home_id, 'name': m.home.name, 'name_ko': team_ko(m.home.name),
                     'short_name': m.home.short_name},
            'away': {'id': m.away_id, 'name': m.away.name, 'name_ko': team_ko(m.away.name),
                     'short_name': m.away.short_name},
            'home_difficulty': diff(m.away), 'away_difficulty': diff(m.home),
        })
    return Response(data)


@api_view(['GET'])
def probabilities(request, league_id):
    league = get_object_or_404(League, pk=league_id)
    return Response(_run(league, {}, [], 10000, seed=SIM_SEED))


def _check_sim_limits(request, overrides, modifiers):
    """멤버쉽에 따른 시뮬레이터 제한. 누구인지 알 수 없으면 무료로 본다."""
    from community import membership  # 순환 참조 방지
    from community.services import find_user
    user = find_user(request)
    membership.require(user, 'sim_results', len(overrides), '시뮬레이터 결과 지정은')
    membership.require(user, 'sim_scenarios', len(set(modifiers)), '시나리오는')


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
    _check_sim_limits(request, overrides, modifiers)
    rows = _run(league, overrides, modifiers, n, seed=SIM_SEED)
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
    qs = Match.objects.filter(league=league, played=False).exclude(status='cancelled').filter(
        Q(home_id=team_id) | Q(away_id=team_id)).select_related('home', 'away')[:8]
    out = []
    for m in qs:
        win, lose = ('H', 'A') if m.home_id == team_id else ('A', 'H')
        w = {r['id']: r for r in _run(league, {m.id: win}, [], 2000)}[team_id]['title']
        l = {r['id']: r for r in _run(league, {m.id: lose}, [], 2000)}[team_id]['title']
        out.append({'id': m.id, 'round': m.round, 'home': m.home.name, 'away': m.away.name,
                    'home_ko': team_ko(m.home.name), 'away_ko': team_ko(m.away.name),
                    'swing': round(w - l, 1), 'title_if_win': w, 'title_if_lose': l})
    out.sort(key=lambda x: -x['swing'])
    return Response({'base_title': base, 'matches': out[:3]})


# ---------- Matchday Live ----------
import os  # noqa: E402

from rest_framework.exceptions import NotFound, PermissionDenied  # noqa: E402

from .live import apply_event, snapshot_data  # noqa: E402
from .models import MatchEvent, ProbSnapshot  # noqa: E402


@api_view(['POST'])
def live_event(request, match_id):
    """경기 이벤트 입력 (운영/데이터 피드용: X-Admin-Key 필요)."""
    if request.headers.get('X-Admin-Key') != os.getenv('ADMIN_API_KEY', 'dev-admin-key'):
        raise PermissionDenied('admin key required')
    match = Match.objects.select_related('home', 'away', 'league').get(pk=match_id)
    kind = request.data.get('kind')
    if kind not in MatchEvent.KINDS:
        return Response({'detail': 'invalid kind'}, status=400)
    event = apply_event(match, kind, int(request.data.get('minute', 0)), request.data.get('team'))
    return Response({'id': event.id, 'text': event.text, 'briefing': event.briefing})


@api_view(['GET'])
def live_overview(request, league_id):
    league = League.objects.get(pk=league_id)
    live_matches = Match.objects.filter(league=league, status='live').select_related('home', 'away')
    recent = MatchEvent.objects.filter(match__league=league).select_related('match').order_by('-id')[:1]
    snaps = list(ProbSnapshot.objects.filter(league=league).select_related('event')[:60])
    names = {t.id: t.name for t in Team.objects.filter(league=league)}
    if snaps:
        last = snaps[-1].data
        top_ids = sorted(last, key=lambda t: -last[t]['title'])[:5]
    else:
        top_ids = []
    timeline = [{'minute': s.minute, 'label': s.event.text if s.event else '',
                 'title': {names[int(t)]: s.data[str(t)]['title'] if str(t) in s.data else s.data[t]['title']
                           for t in top_ids}} for s in snaps]
    return Response({
        'matches': [{'id': m.id, 'home': m.home.name, 'away': m.away.name,
                     'home_ko': team_ko(m.home.name), 'away_ko': team_ko(m.away.name), 'home_goals': m.home_goals,
                     'away_goals': m.away_goals, 'minute': m.minute} for m in live_matches],
        'briefing': recent[0].briefing if recent else '',
        'events': [{'minute': e.minute, 'kind': e.kind, 'text': e.text}
                   for e in MatchEvent.objects.filter(match__league=league).order_by('-id')[:15]],
        'timeline': timeline,
        'names_ko': {n: team_ko(n) for n in names.values()},  # timeline 의 title 키(영문) → 한글
    })


# ---------- 확률 타임라인 ----------
from . import ai, timeline  # noqa: E402
from .models import TimelinePoint  # noqa: E402


def _timeline_access(request, league_id):
    """(리그, 팀, 볼 수 있는 점 목록, 잠긴 라운드 수). 멤버쉽에 따라 최근 라운드만 열린다."""
    from community import membership  # 순환 참조 방지
    from community.services import find_user
    league = get_object_or_404(League, pk=league_id)
    if 'team' not in request.query_params:
        raise ValidationError({'team': '필수 항목입니다'})
    team = get_object_or_404(Team, pk=_int(request.query_params['team'], 'team'), league=league)
    points = timeline.team_points(league, team)
    limit = membership.limit(find_user(request), 'timeline_rounds')
    visible = points if limit is None else points[-limit:]
    return league, team, visible, len(points) - len(visible)


@api_view(['GET'])
def probability_timeline(request, league_id):
    """?team=id → 라운드별 우승·4강·강등 확률과 해설."""
    _, team, points, locked = _timeline_access(request, league_id)
    return Response({'team': team.id, 'locked': locked, 'points': points})


@api_view(['GET'])
def timeline_commentary(request, league_id, round_no):
    """한 라운드의 해설을 AI 로 다듬는다. 성공한 문장은 저장해 다시 호출하지 않는다."""
    league, team, points, _ = _timeline_access(request, league_id)
    point = next((p for p in points if p['round'] == round_no), None)
    if point is None:
        raise NotFound('볼 수 있는 기록이 없어요')
    draft, text = point['commentary'], point['ai_commentary']
    if not text:
        text = ai.rewrite(draft)
        if text:
            with transaction.atomic():
                saved = TimelinePoint.objects.select_for_update().get(
                    league=league, season=league.season, round=round_no)
                # AI 호출 사이에 기록·결과가 바뀌었으면 옛 초안으로 만든 문장은 버린다
                current = next(p['commentary'] for p in timeline.team_points(league, team) if p['round'] == round_no)
                if current == draft:
                    saved.ai_text = {**saved.ai_text, str(team.id): text}
                    saved.save(update_fields=['ai_text', 'updated'])
                else:
                    draft, text = current, None
    return Response({'round': round_no, 'commentary': text or draft, 'ai': bool(text)})



# ---------- 응원 가이드 ----------
from . import rooting  # noqa: E402


@api_view(['GET'])
def rooting_guide(request, league_id):
    """?team=id → 다음 라운드의 다른 경기에서 응원할 결과."""
    league = get_object_or_404(League, pk=league_id)
    if 'team' not in request.query_params:
        raise ValidationError({'team': '필수 항목입니다'})
    team = get_object_or_404(Team, pk=_int(request.query_params['team'], 'team'), league=league)
    return Response(rooting.guide(league, team))
