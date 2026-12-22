import logging
import math
import random
import secrets

from django.db import transaction
from rest_framework.exceptions import AuthenticationFailed

from accounts.services import account_from_request
from matches.models import Match
from matches.names import team_ko
from matches.views import _run

from . import membership, points
from .models import AlertRule, AppUser, MatchPrediction, Notification, Prediction

log = logging.getLogger(__name__)

TIERS = [(70, '인간 옵타'), (50, '축구 도사'), (30, '평범한 팬'), (0, '축알못')]


def get_user(request):
    account = account_from_request(request)
    if account:
        return account.app_user
    did = request.headers.get('X-Device-Id', '').strip()
    if len(did) < 8:
        raise AuthenticationFailed('X-Device-Id header required')
    user, _ = AppUser.objects.get_or_create(
        device_id=did, defaults={'nickname': f'팬#{random.randint(1000, 9999)}'})
    return user


def find_user(request):
    """식별 정보가 있으면 그 유저, 없으면 None (새로 만들지 않는다)."""
    account = account_from_request(request)
    if account:
        return account.app_user
    did = request.headers.get('X-Device-Id', '').strip()
    return AppUser.objects.filter(device_id=did).first() if did else None


def user_stats(user):
    """우승 예측과 경기 예측을 합친 적중률. 랭킹도 같은 기준이다."""
    champion = user.predictions.filter(settled=True)
    matches = user.match_predictions.filter(correct__isnull=False)
    total = champion.count() + matches.count()
    hits = champion.filter(correct=True).count() + matches.filter(correct=True).count()
    rate = round(hits / total * 100, 1) if total else None
    tier = '미평가'
    if total:
        tier = next(name for th, name in TIERS if rate >= th)
    return {'settled': total, 'hits': hits, 'hit_rate': rate, 'tier': tier}


def user_json(user):
    return {'id': user.id, 'nickname': user.nickname, 'points': user.points, 'plan': membership.plan_of(user),
            'badge': user.badge,
            'favorite_team_id': user.favorite_team_id, **user_stats(user)}


def new_api_key():
    return 'vk_' + secrets.token_hex(16)


def new_widget_key():
    return 'wk_' + secrets.token_hex(16)


@transaction.atomic
def settle(league, champion_team, top_team_ids):
    """시즌 종료 정산. 적중 시 stake * (100 / AI확률) 배당(최대 20배), 실패 시 stake 차감."""
    # 예측 저장과 같은 순서(유저 → 예측)로 잠가 교착을 피한다
    pending = Prediction.objects.filter(league=league, settled=False).values('user_id')
    list(AppUser.objects.select_for_update().filter(pk__in=pending).order_by('pk'))
    for p in Prediction.objects.select_for_update().filter(league=league, settled=False):
        p.correct = (p.team_id == champion_team.id) if p.kind == 'champion' else p.team_id in top_team_ids
        mult = min(20.0, 100 / max(p.ai_prob, 2.0))
        p.payout = round(p.stake * (mult - 1)) if p.correct else -p.stake
        p.settled = True
        p.save(update_fields=['correct', 'payout', 'settled'])  # 정산은 예측을 바꾼 것이 아니므로 updated 는 그대로
        points.add(p.user, p.payout, '우승 예측 정산')


def _poisson_pmf(k, lam):
    return math.exp(-lam) * lam ** k / math.factorial(k)


def win_probs(m, base=1.35, adv=1.25):
    lh = base * m.home.attack * m.away.defense * adv
    la = base * m.away.attack * m.home.defense / adv
    ph = pd = pa = 0.0
    for i in range(9):
        for j in range(9):
            p = _poisson_pmf(i, lh) * _poisson_pmf(j, la)
            if i > j: ph += p
            elif i == j: pd += p
            else: pa += p
    return ph, pd, pa


def upset_prob(m):
    """약팀(전력 낮은 쪽)이 이기거나 비길 확률이 아닌, '약팀 승리' 확률(%)."""
    ph, _, pa = win_probs(m)
    home_strong = m.home.attack / m.home.defense >= m.away.attack / m.away.defense
    return round((pa if home_strong else ph) * 100, 1)


def check_title_threshold(user, title_probs):
    """선호 구단 우승 확률이 지정값을 넘는 순간 1회 알림. 내려갔다가 다시 넘으면 다시 알림."""
    team = user.favorite_team
    if not user.alert_title or team is None or team.id not in title_probs:
        return None
    current = title_probs[team.id]
    above = current >= user.alert_threshold
    if above == user.title_alert_on:
        return None
    user.title_alert_on = above
    user.save(update_fields=['title_alert_on'])
    if not above:
        return None
    return Notification.objects.create(
        user=user, title=f'{team_ko(team.name)} 우승 확률 {user.alert_threshold}% 돌파', body=f'현재 우승 확률 {current}%입니다.')


RESULT_LABEL = {'H': '홈 승', 'D': '무승부', 'A': '원정 승'}


def prob_change_line(team_id, change):
    """경기 전후 확률 변동 한 줄. 의미 있는 지표(우승 → 강등 순)를 골라 보여 주고, 없으면 빈 문자열."""
    if not change:
        return ''
    before, after = change[0].get(team_id), change[1].get(team_id)
    if not before or not after:
        return ''
    for key, label in (('title', '우승'), ('relegation', '강등')):
        b, a = before[key], after[key]
        if max(a, b) >= 1:
            diff = round(a - b, 1)
            return f'{label} 확률 {b}% → {a}% ({diff:+.1f}%p)'
    return ''


# kind 는 20자 이하여야 해서 강등은 rel 로 줄여 쓴다: prob_<title|top|rel>_<over|under>
PROB_METRICS = {'title': ('title', '우승'), 'top': ('top', '4강'), 'rel': ('relegation', '강등')}
PROB_KINDS = tuple(f'prob_{m}_{d}' for m in PROB_METRICS for d in ('over', 'under'))


def league_rows(league):
    """리그 전 팀의 {팀 id: {title, top, relegation}}."""
    return {r['id']: {'title': r['title'], 'top': r['top'], 'relegation': r['relegation']}
            for r in _run(league, {}, [], 3000, seed=7)}


def prob_rule_state(rule, row):
    """(현재 값, 조건 충족 여부). kind 는 prob_<지표>_<over|under>."""
    _, metric, direction = rule.kind.split('_')
    cur = row[PROB_METRICS[metric][0]]
    return cur, (cur >= rule.threshold if direction == 'over' else cur <= rule.threshold)


@transaction.atomic  # 상태 변경과 알림 저장은 함께 반영되거나 함께 취소된다
def fire_prob_rule(rule, row):
    """조건을 새로 만족한 순간에만 알린다. 조건이 풀렸다가 다시 만족하면 다시 알린다."""
    cur, met = prob_rule_state(rule, row)
    key = 'on' if met else ''
    # 바뀐 것이 없으면 DB 를 건드리지 않는다. 오래 걸린 평가가 그 사이 저장된 'on' 을 지워 다시 알리게 되는 것을 막는다
    if rule.last_fired_key == key:
        return None
    # 수동 확인과 경기 종료 평가가 겹칠 수 있어, 읽어 둔 값이 아니라 DB 에서 상태를 바꾼 쪽만 알린다
    if not AlertRule.objects.filter(pk=rule.pk).exclude(last_fired_key=key).update(last_fired_key=key):
        return None
    rule.last_fired_key = key
    if not met:
        return None
    _, metric, direction = rule.kind.split('_')
    label = PROB_METRICS[metric][1]
    return Notification.objects.create(
        user=rule.user, title=f"{team_ko(rule.team.name)} {label} 확률 {rule.threshold:.0f}% {'이상' if direction == 'over' else '이하'}",
        body=f'현재 {label} 확률 {cur}%입니다.')


def evaluate_prob_rules(league, rows, user=None):
    """리그의 확률 조건 알림을 평가한다. 이용권이 끝났으면 저장만 해 두고 현재 한도만큼만 평가한다."""
    qs = AlertRule.objects.filter(league=league, kind__in=PROB_KINDS).select_related('user', 'team').order_by('user_id', 'id')
    if user:
        qs = qs.filter(user=user)
    allowed, created = {}, []
    for rule in qs:
        if rule.user_id not in allowed:
            cap = membership.limit(rule.user, 'prob_alerts')
            ids = rule.user.rules.filter(kind__in=PROB_KINDS).order_by('id').values_list('id', flat=True)
            allowed[rule.user_id] = set(ids if cap is None else ids[:cap])
        row = rows.get(rule.team_id)
        if rule.id in allowed[rule.user_id] and row:
            notice = fire_prob_rule(rule, row)
            if notice:
                created.append(notice)
    return created


@transaction.atomic
def notify_match_result(match, title_probs, change=None, rows=None):
    """경기 종료 시: 예측 결과, 선호 구단 결과, 우승 확률 돌파 알림.

    change: (경기 전 확률, 경기 후 확률). 각각 {팀 id: {title, top, relegation}}. 주면 선호 구단 알림에 확률 변동을 덧붙인다.
    """
    hg, ag = match.home_goals or 0, match.away_goals or 0
    result = 'H' if hg > ag else 'A' if ag > hg else 'D'
    score = f'{team_ko(match.home.name)} {hg}-{ag} {team_ko(match.away.name)}'
    for p in MatchPrediction.objects.select_related('user').filter(match=match, correct__isnull=True):
        p.correct = p.pick == result
        # 동시에 처리하는 요청 중 처음 바꾼 쪽만 보상한다
        if not MatchPrediction.objects.filter(pk=p.pk, correct__isnull=True).update(correct=p.correct):
            continue
        earned = points.reward(p.user, points.HIT_REWARD, '경기 예측 적중') if p.correct else 0
        if p.user.alert_predictions:
            bonus = f' · +{earned}P' if earned else ''
            Notification.objects.create(
                user=p.user, title='예측 적중!' if p.correct else '예측이 빗나갔어요',
                body=f'{score} · 내 예측: {RESULT_LABEL[p.pick]}{bonus}')
    for user in AppUser.objects.filter(alert_favorite=True, favorite_team_id__in=[match.home_id, match.away_id]):
        mine, other = (hg, ag) if user.favorite_team_id == match.home_id else (ag, hg)
        outcome = '승리' if mine > other else '패배' if mine < other else '무승부'
        line = prob_change_line(user.favorite_team_id, change)
        Notification.objects.create(
            user=user, title=f'{team_ko(user.favorite_team.name)} {outcome}', body=f'{score}\n{line}' if line else score)
    for user in AppUser.objects.select_related('favorite_team').filter(
            alert_title=True, favorite_team__league=match.league):
        check_title_threshold(user, title_probs)
    if AlertRule.objects.filter(league=match.league, kind__in=PROB_KINDS).exists():
        try:  # 조건 알림이 잘못돼도 경기 결과 처리(정산·알림)는 멈추지 않는다
            with transaction.atomic():
                evaluate_prob_rules(match.league, rows or league_rows(match.league))
        except Exception:
            log.exception('확률 조건 알림 평가 실패')


def check_alerts(user):
    """규칙을 평가해 조건 충족 시 알림 생성 (중복 방지)."""
    created = []
    team = user.favorite_team
    if user.alert_title and team:
        probs = {r['id']: r['title'] for r in _run(team.league, {}, [], 3000, seed=7)}
        notice = check_title_threshold(user, probs)
        if notice:
            created.append(notice)
    # 이용권이 끝나면 저장된 규칙은 두고, 현재 멤버쉽 한도만큼만 평가한다
    upset_left = membership.limit(user, 'upset_alerts')
    for rule in user.rules.select_related('league', 'team').order_by('id'):
        if rule.kind == 'title_over' and rule.team:
            probs = {r['id']: r for r in _run(rule.league, {}, [], 3000, seed=7)}
            cur = probs[rule.team_id]['title']
            key = 'on' if cur >= rule.threshold else ''
            if key and rule.last_fired_key != key:
                created.append(Notification.objects.create(
                    user=user, title=f'{team_ko(rule.team.name)} 우승 확률 {rule.threshold:.0f}% 돌파',
                    body=f'현재 우승 확률 {cur}%입니다.'))
            if rule.last_fired_key != key:
                rule.last_fired_key = key
                rule.save()
        elif rule.kind == 'upset_kickoff' and upset_left > 0:
            upset_left -= 1
            for m in Match.objects.filter(league=rule.league, status='live', minute__lte=5).select_related('home', 'away'):
                key = f'm{m.id}'
                up = upset_prob(m)
                if up >= rule.threshold and rule.last_fired_key != key:
                    created.append(Notification.objects.create(
                        user=user, title='이변 경기 킥오프',
                        body=f'{team_ko(m.home.name)} vs {team_ko(m.away.name)} · 이변 확률 {up}%'))
                    rule.last_fired_key = key
                    rule.save()
    for league in {r.league for r in user.rules.filter(kind__in=PROB_KINDS).select_related('league')}:
        created += evaluate_prob_rules(league, league_rows(league), user=user)
    return created
