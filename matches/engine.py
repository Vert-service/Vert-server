"""몬테카를로 시즌 시뮬레이션 엔진 (포아송 득점 모델)."""
import numpy as np

HOME_ADV = 1.25
BASE_GOALS = 1.35


def simulate(teams, fixtures, overrides=None, modifiers=None, n=10000, seed=None, live=None):
    """
    teams: [{id, points, goal_diff, goals_for, attack, defense}]
    fixtures: [{id, home, away}]  (남은 경기)
    overrides: {fixture_id: 'H'|'D'|'A'}  유저가 확정한 결과
    modifiers: {team_id: (attack_mult, defense_mult)}
    반환: {team_id: {title, top, relegation, avg_points, avg_rank}}
    """
    if n < 1:
        raise ValueError('n must be >= 1')
    rng = np.random.default_rng(seed)

    def stream(key):
        # seed 지정 시 경기별 독립 난수: 한 경기의 조건이 바뀌어도 다른 경기 결과는 그대로
        return rng if seed is None else np.random.default_rng([seed, key])
    live = live or {}  # {fixture_id: (home_goals, away_goals, frac_left, home_mult, away_mult)}
    overrides = overrides or {}
    modifiers = modifiers or {}
    idx = {t['id']: i for i, t in enumerate(teams)}
    k = len(teams)
    atk = np.array([t['attack'] * modifiers.get(t['id'], (1, 1))[0] for t in teams])
    dfn = np.array([t['defense'] * modifiers.get(t['id'], (1, 1))[1] for t in teams])
    pts = np.tile(np.array([t['points'] for t in teams], dtype=np.float64), (n, 1))
    gd = np.tile(np.array([t['goal_diff'] for t in teams], dtype=np.float64), (n, 1))
    gf = np.tile(np.array([t['goals_for'] for t in teams], dtype=np.float64), (n, 1))

    for f in fixtures:
        h, a = idx[f['home']], idx[f['away']]
        forced = overrides.get(f['id'])
        lam_h = BASE_GOALS * atk[h] * dfn[a] * HOME_ADV
        lam_a = BASE_GOALS * atk[a] * dfn[h] / HOME_ADV
        base_h = base_a = 0
        if f['id'] in live:
            base_h, base_a, frac, hm, am = live[f['id']]
            lam_h, lam_a = lam_h * frac * hm, lam_a * frac * am
        match_rng = stream(f['id'])
        hg = base_h + match_rng.poisson(lam_h, n)
        ag = base_a + match_rng.poisson(lam_a, n)
        if forced:  # 지정 결과와 일치하도록 득점 조정
            if forced == 'H':
                hg = np.where(hg <= ag, ag + 1, hg)
            elif forced == 'A':
                ag = np.where(ag <= hg, hg + 1, ag)
            else:
                ag = hg
        pts[:, h] += np.where(hg > ag, 3, np.where(hg == ag, 1, 0))
        pts[:, a] += np.where(ag > hg, 3, np.where(hg == ag, 1, 0))
        gd[:, h] += hg - ag
        gd[:, a] += ag - hg
        gf[:, h] += hg
        gf[:, a] += ag

    # 승점 > 득실 > 다득점 > 무작위 순으로 정렬 키
    key = pts * 1e6 + gd * 1e3 + gf + stream(0).random((n, k)) * 0.5
    order = np.argsort(-key, axis=1)
    rank = np.empty_like(order)
    rows = np.arange(n)[:, None]
    rank[rows, order] = np.arange(k)[None, :]
    return rank, pts


def summarize(teams, rank, pts, champion_spots, top_spots, relegation_spots):
    k = len(teams)
    out = {}
    for i, t in enumerate(teams):
        r = rank[:, i]
        out[t['id']] = {
            'title': round(float((r < champion_spots).mean()) * 100, 1),
            'top': round(float((r < top_spots).mean()) * 100, 1),
            'relegation': round(float((r >= k - relegation_spots).mean()) * 100, 1),
            'avg_points': round(float(pts[:, i].mean()), 1),
            'avg_rank': round(float(r.mean()) + 1, 1),
        }
    return out
