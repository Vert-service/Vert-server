"""라이브 이벤트 반영, 확률 스냅샷, AI 브리핑(규칙 초안 + AI 다듬기)."""
from . import ai
from .models import Match, MatchEvent, ProbSnapshot, Team
from .timeline import record_safely
from .views import _run
from .names import team_ko

SNAP_N = 3000
SNAP_SEED = 7  # 같은 난수 → 이벤트 전후 차이만 순수하게 반영


def snapshot_data(league):
    return {r['id']: {'title': r['title'], 'top': r['top'], 'relegation': r['relegation']}
            for r in _run(league, {}, [], SNAP_N, seed=SNAP_SEED)}


def pre_match_snapshot(match):
    """킥오프 시점의 전 팀 확률 {팀 id: {title, top, relegation}}. 기록이 없으면 None."""
    snap = ProbSnapshot.objects.filter(event__match=match, event__kind='kickoff').order_by('id').first()
    return {int(t): row for t, row in snap.data.items()} if snap else None


def make_briefing(event, before, after, names):
    """결과를 해석한 한 단락. (확률 변동 기반 규칙 초안. AI 키가 있으면 apply_event에서 ai.rewrite로 다듬는다)"""
    def delta(key):
        return {t: round(after[t][key] - before[t][key], 1) for t in after}

    title, rel = delta('title'), delta('relegation')
    involved = {event.match.home_id, event.match.away_id}
    movers = sorted(title, key=lambda t: -abs(title[t]))
    lines = []
    if event.text:
        lines.append(event.text + '.')
    if movers and abs(title[movers[0]]) >= 0.1:
        t = movers[0]
        lines.append(f"{names[t]}의 우승 확률이 {abs(title[t])}%p {'상승' if title[t] > 0 else '하락'}했습니다.")
    head = movers[0] if movers else None
    outside = [t for t in movers if t not in involved and t != head and abs(title[t]) >= 0.1]
    if outside:
        t = outside[0]
        lines.append(f"나비효과: 이 경기와 직접 관계없는 {names[t]}의 우승 확률도 "
                     f"{abs(title[t])}%p {'올랐습니다' if title[t] > 0 else '떨어졌습니다'}.")
    rm = sorted(rel, key=lambda t: -abs(rel[t]))
    if rm and abs(rel[rm[0]]) >= 1.0:
        t = rm[0]
        lines.append(f"강등권에서는 {names[t]}의 강등 확률이 {abs(rel[t])}%p {'상승' if rel[t] > 0 else '하락'}했습니다.")
    return ' '.join(lines) or '확률에 유의미한 변화는 없습니다.'


def apply_event(match, kind, minute, team_id=None):
    league = match.league
    names = {t.id: team_ko(t.name) for t in Team.objects.filter(league=league)}
    before = snapshot_data(league)
    text = ''
    if kind == 'kickoff':
        match.status = 'live'
        match.home_goals = match.home_goals or 0
        match.away_goals = match.away_goals or 0
        text = f'{team_ko(match.home.name)} vs {team_ko(match.away.name)} 킥오프'
    elif kind == 'goal':
        if team_id == match.home_id:
            match.home_goals = (match.home_goals or 0) + 1
        else:
            match.away_goals = (match.away_goals or 0) + 1
        text = (f'{minute}분 {names[team_id]} 득점 '
                f'({match.home_goals}-{match.away_goals})')
    elif kind == 'red':
        mine, other = ('home_mult', 'away_mult') if team_id == match.home_id else ('away_mult', 'home_mult')
        setattr(match, mine, getattr(match, mine) * 0.6)
        setattr(match, other, getattr(match, other) * 1.3)
        text = f'{minute}분 {names[team_id]} 선수 퇴장'
    elif kind == 'injury':
        mine = 'home_mult' if team_id == match.home_id else 'away_mult'
        setattr(match, mine, getattr(match, mine) * 0.9)
        text = f'{minute}분 {names[team_id]} 핵심 선수 부상 교체'
    elif kind == 'fulltime':
        match.status, match.played = 'finished', True
        hg, ag = match.home_goals or 0, match.away_goals or 0
        for team, gf, ga in ((match.home, hg, ag), (match.away, ag, hg)):
            team.points += 3 if gf > ga else 1 if gf == ga else 0
            team.goal_diff += gf - ga
            team.goals_for += gf
            team.save()
        text = f'종료 {team_ko(match.home.name)} {hg}-{ag} {team_ko(match.away.name)}'
    match.minute = 90 if kind == 'fulltime' else minute
    match.save()
    event = MatchEvent.objects.create(match=match, minute=match.minute, kind=kind, team_id=team_id, text=text)
    after = snapshot_data(league)
    draft = make_briefing(event, before, after, names)
    event.briefing = ai.rewrite(draft) or draft
    event.save()
    ProbSnapshot.objects.create(league=league, event=event, minute=match.minute, data=after)
    if kind == 'fulltime':
        from community.services import notify_match_result  # 순환 참조 방지
        baseline = pre_match_snapshot(match)  # 종료 직전이 아니라 킥오프 시점 기준으로 비교한다
        notify_match_result(match, {team: row['title'] for team, row in after.items()},
                            change=(baseline, after) if baseline else None, rows=after)
        record_safely(league)
    return event
