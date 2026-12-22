"""확률 타임라인: 라운드가 끝날 때의 확률을 남기고, 팀별 흐름과 해설을 만든다."""
import logging

from django.db import transaction
from django.utils import timezone

from . import engine
from .models import Match, Team, TimelinePoint
from .names import team_ko

SIMS = 3000
SEED = 7  # 같은 난수 → 라운드 사이의 차이만 순수하게 반영
METRICS = (('title', '우승'), ('relegation', '강등'))
log = logging.getLogger(__name__)


def _probs(league, teams, fixtures, live=None):
    rank, pts = engine.simulate(teams, fixtures, {}, {}, n=SIMS, seed=SEED, live=live)
    probs = engine.summarize(teams, rank, pts, league.champion_spots, league.top_spots, league.relegation_spots)
    return {str(tid): {k: p[k] for k in ('title', 'top', 'relegation')} for tid, p in probs.items()}


def _score(match):
    """득점 없이 종료 처리된 경기는 점수가 비어 있을 수 있다 (apply_event 처럼 0으로 본다)."""
    return match.home_goals or 0, match.away_goals or 0


def _snapshot(league, upto=None):
    """upto 라운드까지의 결과만 반영한 확률. upto 가 없으면 지금 상태.

    되돌려 계산할 때 팀 전력은 지금 값을 쓰므로 당시 예측과는 다를 수 있다.
    """
    teams = {t['id']: t for t in Team.objects.filter(league=league).values(
        'id', 'points', 'goal_diff', 'goals_for', 'attack', 'defense')}
    fixtures, live = [], {}
    for m in Match.objects.filter(league=league).exclude(status='cancelled'):
        later = upto is not None and m.round > upto
        if m.played and later:
            # 그 뒤에 치른 경기는 승점·득실에서 빼고 남은 경기로 되돌린다
            hg, ag = _score(m)
            for tid, gf, ga in ((m.home_id, hg, ag), (m.away_id, ag, hg)):
                teams[tid]['points'] -= 3 if gf > ga else 1 if gf == ga else 0
                teams[tid]['goal_diff'] -= gf - ga
                teams[tid]['goals_for'] -= gf
        elif m.played:
            continue
        elif upto is None and m.status == 'live':  # 지난 라운드 되돌리기에는 지금의 라이브 상황을 섞지 않는다
            live[m.id] = (*_score(m), max(0.0, (90 - m.minute) / 90), m.home_mult, m.away_mult)
        fixtures.append({'id': m.id, 'home': m.home_id, 'away': m.away_id})
    return _probs(league, list(teams.values()), fixtures, live)


def current_round(league):
    """결과가 나온 가장 뒤 라운드 (연기된 경기가 늦게 끝나도 과거 라운드를 덮어쓰지 않는다)."""
    last = Match.objects.filter(league=league, played=True).order_by('-round').first()
    return last.round if last else None


def record(league):
    """지금 확률을 현재 라운드의 기록으로 남긴다."""
    round_ = current_round(league)
    if round_ is None:
        return None
    point, _ = TimelinePoint.objects.update_or_create(
        league=league, season=league.season, round=round_,
        defaults={'data': _snapshot(league), 'estimated': False, 'ai_text': {}})
    return point


def record_safely(league):
    """타임라인 저장이 실패해도 경기 결과 반영·알림은 멈추지 않는다."""
    try:
        with transaction.atomic():
            record(league)
    except Exception:
        log.exception('타임라인 저장 실패')


def backfill(league):
    """기록이 없는 지난 라운드를 되돌려 계산해 채운다. 실제로 기록한 값은 건드리지 않는다."""
    last = current_round(league)
    if last is None:
        return 0
    kept = set(TimelinePoint.objects.filter(league=league, season=league.season, estimated=False)
               .values_list('round', flat=True))
    made = 0
    for round_ in range(1, last + 1):
        if round_ in kept:
            continue
        values = {'data': _snapshot(league, upto=round_), 'estimated': True, 'ai_text': {}}
        point, created = TimelinePoint.objects.get_or_create(
            league=league, season=league.season, round=round_, defaults=values)
        # 위에서 확인한 뒤에 record 가 실제 값을 썼을 수 있으므로, 아직 추정값일 때만 덮어쓴다
        if created or TimelinePoint.objects.filter(pk=point.pk, estimated=True).update(**values, updated=timezone.now()):
            made += 1
    return made


def _result(match, team_id):
    home = match.home_id == team_id
    hg, ag = _score(match)
    gf, ga = (hg, ag) if home else (ag, hg)
    opponent = match.away if home else match.home
    return {'opponent': opponent.name, 'opponent_ko': team_ko(opponent.name), 'home': home,
            'goals_for': gf, 'goals_against': ga, 'outcome': 'W' if gf > ga else 'L' if gf < ga else 'D'}


def _commentary(team_id, results, now, before, names):
    """결과와 확률 변동만으로 만드는 규칙 기반 해설."""
    key = str(team_id)
    lines = []
    if results:
        for r in results:
            outcome = {'W': '승리', 'D': '무승부', 'L': '패배'}[r['outcome']]
            lines.append(f"{r['opponent_ko']}전 {r['goals_for']}-{r['goals_against']} {outcome}.")
    else:
        lines.append('이번 라운드에는 경기 결과가 없어요.')
    if before and key in before:
        for metric, label in METRICS:
            a, b = before[key][metric], now[key][metric]
            if max(a, b) >= 1:
                lines.append(f'{label} 확률 {a}% → {b}% ({b - a:+.1f}%p).')
                break
        movers = [(abs(now[t]['title'] - before[t]['title']), t) for t in now if t != key and t in before and t in names]
        if movers:
            size, other = max(movers)
            if size >= 1:
                diff = now[other]['title'] - before[other]['title']
                lines.append(f'같은 기간 {names[other]} 우승 확률은 {diff:+.1f}%p 움직였어요.')
    return ' '.join(lines)


def team_points(league, team):
    """팀의 라운드별 기록 (오래된 순). commentary 는 규칙 기반 문장."""
    points = list(TimelinePoint.objects.filter(league=league, season=league.season))
    names = {str(t.id): team_ko(t.name) for t in Team.objects.filter(league=league)}
    matches = {}
    qs = Match.objects.filter(league=league, played=True)
    for m in qs.select_related('home', 'away'):
        if team.id in (m.home_id, m.away_id):
            matches.setdefault(m.round, []).append(_result(m, team.id))
    out, before = [], None
    for p in points:
        row = p.data.get(str(team.id))
        if row is None:
            continue
        results = matches.get(p.round, [])
        out.append({'round': p.round, **row, 'estimated': p.estimated, 'results': results,
                    'commentary': _commentary(team.id, results, p.data, before, names),
                    'ai_commentary': p.ai_text.get(str(team.id))})
        before = p.data
    return out
