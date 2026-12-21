"""경로 계산기: 응원팀이 다음 N경기에서 몇 승을 해야 목표 확률에 닿는지 계산한다."""
from django.db.models import F, Q

from matches.models import Match
from matches.names import team_ko
from matches.views import _run

SIMS = 2000
SEED = 7  # 같은 난수 → 승수 사이의 차이만 순수하게 반영
MAX_GAMES = 8
GOALS = {
    'title': lambda r: r['title'],
    'top': lambda r: r['top'],
    'survive': lambda r: round(100 - r['relegation'], 1),
}


def compute(league, team, goal, target, games):
    """다음 games 경기 중 k승, 나머지는 패배로 가정했을 때의 목표 달성 확률.

    min_wins 는 target% 이상이 되는 가장 적은 승수 (닿을 수 없으면 None).
    """
    pick = GOALS[goal]
    upcoming = list(Match.objects.filter(league=league, played=False).exclude(status='cancelled')
                    .filter(Q(home=team) | Q(away=team)).select_related('home', 'away')
                    .order_by(F('kickoff').asc(nulls_last=True), 'round', 'id')[:games])  # 킥오프가 없으면 라운드 순

    def prob(overrides):
        return next(pick(r) for r in _run(league, overrides, [], SIMS, seed=SEED) if r['id'] == team.id)

    rows = []
    for k in range(len(upcoming) + 1):
        overrides = {}
        for i, m in enumerate(upcoming):
            win, lose = ('H', 'A') if m.home_id == team.id else ('A', 'H')
            overrides[m.id] = win if i < k else lose
        rows.append({'wins': k, 'prob': prob(overrides)})
    return {
        'base': prob({}),
        'min_wins': next((r['wins'] for r in rows if r['prob'] >= target), None),
        'rows': rows,
        'matches': [{'round': m.round, 'home': m.home.name, 'away': m.away.name,
                     'home_ko': team_ko(m.home.name), 'away_ko': team_ko(m.away.name)} for m in upcoming],
    }
