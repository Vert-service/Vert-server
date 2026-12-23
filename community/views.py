import hmac
import math
from collections import defaultdict

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_GET
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from matches.dates import KST, predict_window
from matches.models import League, Match, Team
from matches.names import team_ko
from matches.views import _run

from . import membership, pathcalc, points, ranking, services, store
from .models import AlertRule, AppUser, DeviceToken, MatchPrediction, Notification, PathRun, Prediction, SavedPath
from .services import check_alerts, get_user, user_json


@api_view(['GET', 'PATCH'])
def me(request):
    user = get_user(request)
    if request.method == 'PATCH':
        if 'nickname' in request.data:
            user.nickname = str(request.data['nickname'])[:30] or user.nickname
        if 'favorite_team_id' in request.data:
            user.favorite_team = Team.objects.filter(pk=request.data['favorite_team_id']).first()
            user.title_alert_on = False
        user.save()
    return Response(user_json(user))


@api_view(['GET', 'POST'])
def predictions(request, league_id):
    user = get_user(request)
    league = League.objects.get(pk=league_id)
    if request.method == 'POST':
        d = request.data
        kind = d.get('kind')
        if kind not in Prediction.KINDS:
            return Response({'detail': 'invalid kind'}, status=400)
        conf, stake = int(d.get('confidence', 0)), int(d.get('stake', 0))
        team = Team.objects.get(pk=d['team'], league=league)
        probs = {r['id']: r for r in _run(league, {}, [], 3000, seed=7)}  # 느려서 잠금 밖에서 계산
        ai = probs[team.id]['title'] if kind == 'champion' else probs[team.id]['top']
        with transaction.atomic():
            user = points.lock(user)
            previous = Prediction.objects.filter(user=user, league=league, team=team, kind=kind).first()
            if previous and previous.settled and (previous.confidence, previous.stake) != (conf, stake):
                return Response({'detail': '정산이 끝난 예측은 바꿀 수 없어요'}, status=400)
            budget = points.available(user) + (previous.stake if previous and not previous.settled else 0)
            if not (1 <= conf <= 99) or stake < 10 or stake > budget:
                return Response({'detail': '신뢰도(1~99) 또는 포인트가 올바르지 않습니다'}, status=400)
            if not previous:
                membership.require(user, 'champion_picks', user.predictions.filter(settled=False).count() + 1,
                                   '진행 중인 우승 예측은')
            # 같은 값을 다시 보내면 그대로 둔다 (시각·당시 AI 확률을 유지해 인증 카드가 흔들리지 않게)
            if not previous or (previous.confidence, previous.stake) != (conf, stake):
                Prediction.objects.update_or_create(
                    user=user, league=league, team=team, kind=kind,
                    defaults={'confidence': conf, 'stake': stake, 'ai_prob': ai})
    qs = Prediction.objects.filter(user=user, league=league).select_related('team')
    return Response([{'id': p.id, 'team': p.team.name, 'team_ko': team_ko(p.team.name), 'team_id': p.team_id, 'kind': p.kind,
                      'confidence': p.confidence, 'stake': p.stake, 'ai_prob': p.ai_prob,
                      'settled': p.settled, 'correct': p.correct, 'payout': p.payout,
                      'created': p.created.isoformat(), 'updated': p.updated.isoformat(),
                      'edited': p.updated > p.created} for p in qs])


@api_view(['GET'])
def crowd(request, league_id):
    """AI vs 인간: 팀별 AI 우승 확률과 유저 집단 예측치(신뢰도 가중)."""
    league = League.objects.get(pk=league_id)
    ai = {r['id']: r for r in _run(league, {}, [], 5000, seed=7)}
    preds = Prediction.objects.filter(league=league, kind='champion')
    fav = request.query_params.get('fandom')  # 특정 팀 팬덤만
    if fav:
        preds = preds.filter(user__favorite_team_id=fav)
    weight = defaultdict(float)
    for p in preds:
        weight[p.team_id] += p.confidence
    total = sum(weight.values())
    rows = [{'id': t, 'name': ai[t]['name'], 'name_ko': ai[t]['name_ko'], 'ai': ai[t]['title'],
             'crowd': round(weight[t] / total * 100, 1) if total else 0.0}
            for t in ai]
    rows.sort(key=lambda r: -max(r['ai'], r['crowd']))
    rows = rows[:8]
    gap = max(rows, key=lambda r: abs(r['crowd'] - r['ai']), default=None)
    headline = headline_ko = ''
    if gap and total:
        headline, headline_ko = (
            f"AI는 {name} 우승 {gap['ai']}%를 봤지만, 유저들은 {gap['crowd']}%를 믿고 있습니다."
            for name in (gap['name'], gap['name_ko']))
    return Response({'headline': headline, 'headline_ko': headline_ko, 'participants': preds.values('user').distinct().count(), 'teams': rows})


@api_view(['GET'])
def overconfidence(request, league_id):
    """하입 지수: 팬들이 자기 팀 우승 확률을 AI 대비 얼마나 높게 보는지(%p)."""
    league = League.objects.get(pk=league_id)
    ai = {r['id']: r['title'] for r in _run(league, {}, [], 5000, seed=7)}
    gaps = defaultdict(list)
    for p in Prediction.objects.filter(league=league, kind='champion').select_related('user'):
        if p.user.favorite_team_id == p.team_id:
            gaps[p.team_id].append(p.confidence - ai[p.team_id])
    names = {t.id: t.name for t in Team.objects.filter(league=league)}
    rows = [{'team_id': t, 'team': names[t], 'team_ko': team_ko(names[t]), 'fans': len(g), 'index': round(sum(g) / len(g), 1)}
            for t, g in gaps.items()]
    rows.sort(key=lambda r: -r['index'])
    return Response(rows)


@api_view(['GET'])
def leaderboard(request):
    """매일 낮 12시 기준 순위."""
    return Response(ranking.latest())


@api_view(['GET', 'POST', 'DELETE'])
def alert_rules(request):
    user = get_user(request)
    if request.method == 'POST':
        d = request.data
        if d.get('kind') in services.PROB_KINDS:
            _add_prob_rule(user, d)
            return Response(_rules_json(user))
        if d.get('kind') not in ('title_over', 'upset_kickoff'):
            return Response({'detail': 'invalid kind'}, status=400)
        league = League.objects.get(pk=d['league'])
        with transaction.atomic():
            user = points.lock(user)
            if d['kind'] == 'upset_kickoff':
                membership.require(user, 'upset_alerts', user.rules.filter(kind='upset_kickoff').count() + 1,
                                   '이변 경기 알림은')
            AlertRule.objects.create(user=user, league=league, kind=d['kind'], team_id=d.get('team'),
                                     threshold=float(d['threshold']))
    if request.method == 'DELETE':
        AlertRule.objects.filter(user=user, pk=request.query_params.get('id')).delete()
    return Response(_rules_json(user))


def _rules_json(user):
    return [{'id': r.id, 'kind': r.kind, 'team': r.team.name if r.team else None,
             'team_ko': team_ko(r.team.name) if r.team else None,
             'threshold': r.threshold} for r in user.rules.select_related('team')]


def _add_prob_rule(user, d):
    """확률 조건 알림(우승·4강·강등 확률이 기준 이상/이하)을 만든다. 이미 조건을 만족하면 조용히 시작한다."""
    if not isinstance(d, dict):
        raise ValidationError('JSON 객체여야 합니다')
    league = get_object_or_404(League, pk=_int_field(d, 'league', 1, 2**31 - 1))
    team = get_object_or_404(Team, pk=_int_field(d, 'team', 1, 2**31 - 1), league=league)
    threshold = _int_field(d, 'threshold', 1, 99)
    def require_room(u):
        membership.require(u, 'prob_alerts', u.rules.filter(kind__in=services.PROB_KINDS).count() + 1,
                           '확률 조건 알림은')

    require_room(user)  # 한도가 찬 요청은 시뮬레이션 전에 거절한다
    row = services.league_rows(league)[team.id]  # 느려서 잠금 밖에서 계산
    with transaction.atomic():
        user = points.lock(user)
        require_room(user)  # 동시 요청 대비, 잠금 안에서 다시 확인
        rule = AlertRule(user=user, league=league, team=team, kind=d['kind'], threshold=threshold)
        rule.last_fired_key = 'on' if services.prob_rule_state(rule, row)[1] else ''
        rule.save()


@api_view(['GET', 'POST'])
def notifications(request):
    user = get_user(request)
    if request.method == 'POST':
        user.notifications.update(read=True)
    return Response([{'id': n.id, 'title': n.title, 'body': n.body, 'read': n.read,
                      'created': n.created.isoformat()} for n in user.notifications.all()[:50]])


@api_view(['POST'])
def alerts_check(request):
    created = check_alerts(get_user(request))
    return Response({'created': len(created)})


@api_view(['POST'])
def register_device(request):
    user = get_user(request)
    DeviceToken.objects.update_or_create(token=request.data['token'],
                                         defaults={'user': user, 'platform': request.data.get('platform', '')})
    return Response({'ok': True})


# ---------- 기본 알림 설정 / 경기 예측 ----------
ALERT_FLAGS = {'predicted_results': 'alert_predictions', 'favorite_results': 'alert_favorite',
               'title_enabled': 'alert_title'}


@api_view(['GET', 'PATCH'])
def alert_preferences(request):
    user = get_user(request)
    if request.method == 'PATCH':
        d = request.data
        for key, field in ALERT_FLAGS.items():
            if key in d:
                if not isinstance(d[key], bool):
                    return Response({'detail': f'{key}는 true/false 여야 합니다'}, status=400)
                setattr(user, field, d[key])
        if 'title_threshold' in d:
            value = d['title_threshold']
            if type(value) is not int or not (5 <= value <= 95) or value % 5:
                return Response({'detail': '확률은 5~95 사이의 5% 단위여야 합니다'}, status=400)
            if value != user.alert_threshold:
                user.alert_threshold, user.title_alert_on = value, False
        user.save()
    return Response({**{k: getattr(user, f) for k, f in ALERT_FLAGS.items()},
                     'title_threshold': user.alert_threshold,
                     'favorite_team': user.favorite_team.name if user.favorite_team else None,
                     'favorite_team_ko': team_ko(user.favorite_team.name) if user.favorite_team else None})


@api_view(['GET', 'POST'])
def match_predictions(request, league_id):
    user = get_user(request)
    league = get_object_or_404(League, pk=league_id)
    now, until = predict_window()
    if request.method == 'POST':
        pick, match_id = request.data.get('pick'), request.data.get('match')
        if pick not in MatchPrediction.PICKS or type(match_id) is not int:
            return Response({'detail': 'match, pick(H/D/A)이 필요합니다'}, status=400)
        match = get_object_or_404(Match, pk=match_id, league=league)
        if match.status != 'scheduled' or match.played or (match.kickoff and match.kickoff <= now):
            return Response({'detail': '시작 전 경기만 예측할 수 있습니다'}, status=400)
        if not match.kickoff or match.kickoff > until:
            return Response({'detail': '모레 경기까지만 예측할 수 있습니다'}, status=400)
        with transaction.atomic():
            user = points.lock(user)
            if not MatchPrediction.objects.filter(user=user, match=match).exists():
                day = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
                membership.require(user, 'match_picks_per_day',
                                   user.match_predictions.filter(created__gte=day).count() + 1, '하루 경기 예측은')
            MatchPrediction.objects.update_or_create(user=user, match=match, defaults={'pick': pick})
    picks = {p.match_id: p for p in MatchPrediction.objects.filter(user=user, match__league=league)}
    qs = Match.objects.filter(league=league, played=False, status='scheduled', kickoff__gt=now,
                              kickoff__lte=until).select_related('home', 'away').order_by('kickoff', 'id')
    return Response([{'id': m.id, 'round': m.round, 'home': m.home.name, 'away': m.away.name,
                      'home_ko': team_ko(m.home.name), 'away_ko': team_ko(m.away.name),
                      'kickoff': m.kickoff.astimezone(KST).isoformat(),
                      'pick': picks[m.id].pick if m.id in picks else None} for m in qs])


# ---------- 멤버쉽 / 포인트 ----------
@api_view(['GET'])
def membership_info(request):
    return Response(_membership_json(get_user(request)))


@api_view(['POST'])
def membership_sync(request):
    """구매·복원 직후 앱이 호출한다. 구독 상태를 RevenueCat 에서 읽어 반영한다."""
    user = get_user(request)
    try:
        store.refresh(user)
    except store.StoreError:
        return Response({'detail': '구독 상태를 확인하지 못했어요. 잠시 후 다시 시도해 주세요'}, status=503)
    return Response(_membership_json(user))


@api_view(['POST'])
def revenuecat_webhook(request):
    """이벤트에 담긴 유저들의 구독 상태를 다시 읽는다. 200 이 아니면 RevenueCat 이 다시 보낸다."""
    expected = settings.REVENUECAT_WEBHOOK_AUTH
    if not expected or not hmac.compare_digest(request.headers.get('Authorization', '').encode(), expected.encode()):
        raise PermissionDenied('허용되지 않은 요청입니다')
    event = request.data.get('event') if isinstance(request.data, dict) else None
    if not isinstance(event, dict):
        raise ValidationError({'event': '이벤트가 없습니다'})
    ids = [event.get('app_user_id'), event.get('original_app_user_id')]
    for key in ('aliases', 'transferred_from', 'transferred_to'):
        ids += event.get(key) or []
    for user in AppUser.objects.filter(store_id__in=[i for i in ids if isinstance(i, str) and i]):
        try:
            store.refresh(user)
        except store.StoreError:
            return Response({'detail': '다시 보내 주세요'}, status=503)
    return Response({'ok': True})


def _membership_json(user):
    plan = membership.plan_of(user)
    if plan == membership.PRO and not user.widget_key:
        _issue_widget_key(user)
    expires = membership.plan_expires(user)
    return {
        'plan': plan, 'expires': expires.isoformat() if expires else None,
        'store_user_id': store.store_id(user),
        'store_plan': membership.store_plan(user),
        'api_key': user.api_key if plan == membership.PRO else None,
        'widget_key': user.widget_key if plan == membership.PRO else None,
        'creator': _creator_json(user),
        'tiers': [{'key': k, 'name': membership.NAMES[k], 'features': membership.features(k)} for k in membership.RANK],
    }


def _issue_widget_key(user):
    # 동시에 처음 조회해도 키가 하나만 정해지게, 비어 있을 때만 쓰고 다시 읽는다
    AppUser.objects.filter(pk=user.pk, widget_key='').update(widget_key=services.new_widget_key())
    user.refresh_from_db(fields=['widget_key'])


def _creator_json(user):
    active = membership.creator_active(user)
    expires = membership.creator_expires(user)
    return {
        'active': active,
        'subscribed': membership.creator_subscribed(user),
        'expires': expires.isoformat() if expires else None,
        'channel_name': user.channel_name if active else '',
        'widget_key': user.widget_key if active else None,
        'api_key': user.api_key if active else None,
        'features': membership.CREATOR_FEATURES,
    }


@api_view(['PATCH'])
def creator_settings(request):
    """{channel_name} → 공유 카드·위젯에 표시할 이름. 비우면 표시하지 않는다."""
    user = get_user(request)
    if not membership.creator_active(user):
        raise PermissionDenied('크리에이터 이용권이 필요해요')
    name = request.data.get('channel_name')
    if not isinstance(name, str):
        raise ValidationError({'channel_name': '문자열이어야 합니다'})
    name = ' '.join(name.split())  # 줄바꿈·연속 공백 제거
    if len(name) > 20:
        raise ValidationError({'channel_name': '20자까지 쓸 수 있어요'})
    user.channel_name = name
    user.save(update_fields=['channel_name'])
    return Response(_creator_json(user))


def _points_json(user):
    return {
        'points': user.points, 'available': points.available(user), 'streak': user.streak,
        'checked_in': user.last_checkin == points.today(), 'badge': user.badge,
        'rules': [f'출석 {points.CHECKIN}P (매일)', f'{points.STREAK_DAYS}일 연속 출석 +{points.STREAK_BONUS}P',
                  f'경기 예측 적중 {points.HIT_REWARD}P', '우승 예측 적중 시 배당 지급', '플러스 1.5배 · 프로 2배 적립'],
        'shop': [{'key': k, 'name': v['name'], 'cost': v['cost'], 'owned': False}
                 for k, v in points.SHOP.items()],
        'history': [{'amount': x.amount, 'reason': x.reason, 'created': x.created.isoformat()}
                    for x in user.point_logs.all()[:20]],
    }


@api_view(['GET'])
def point_status(request):
    return Response(_points_json(get_user(request)))


@api_view(['POST'])
def point_checkin(request):
    user, earned = points.check_in(get_user(request))
    return Response({**_points_json(user), 'earned': earned})


@api_view(['POST'])
def point_redeem(request):
    return Response(_points_json(points.redeem(get_user(request), request.data.get('item'))))


# ---------- Pro ----------
def _has_pro_access(user):
    return bool(user) and (membership.plan_of(user) == membership.PRO or membership.creator_active(user))


def _pro_user(request):
    key = request.headers.get('X-Api-Key') or request.query_params.get('key', '')
    user = AppUser.objects.filter(api_key=key).first() if key else None
    if not _has_pro_access(user):
        raise PermissionDenied('유효한 Pro API 키가 필요합니다')
    return user


@api_view(['GET'])
def pro_status(request):
    user = get_user(request)
    plan = membership.plan_of(user)
    return Response({'plan': plan, 'api_key': user.api_key if plan == membership.PRO else None})


@api_view(['POST'])
def pro_simulate(request, league_id):
    """고해상도: 최대 5만 회 + 팀별 attack/defense(xG) 커스텀."""
    _pro_user(request)
    league = League.objects.get(pk=league_id)
    d = request.data
    params = {int(k): v for k, v in (d.get('team_params') or {}).items()}
    overrides = {int(k): v for k, v in (d.get('overrides') or {}).items() if v in ('H', 'D', 'A')}
    n = min(int(d.get('simulations', 50000)), 50000)
    rows = _run(league, overrides, d.get('modifiers') or [], n, team_params=params)
    return Response({'simulations': n, 'teams': rows})


@api_view(['GET'])
def pro_embed(request, league_id):
    """임베드 위젯 HTML. 다른 사이트의 iframe 에는 ?key=위젯키 로만 넣을 수 있다.

    API 키는 전처럼 직접 열 수 있지만 iframe 은 막아, 공개 페이지에 노출되지 않게 한다.
    """
    key = request.query_params.get('key', '')
    owner = AppUser.objects.filter(widget_key=key).first() if key else None
    public = _has_pro_access(owner)
    if not public:
        _pro_user(request)
    league = League.objects.get(pk=league_id)
    rows = _widget_rows(league)
    body = ''.join(
        f"<tr><td>{r['name']}</td><td><div style='background:#2ee6a6;height:8px;width:{max(r['title'], 0.5) * 2}px'></div></td>"
        f"<td>{r['title']}%</td></tr>" for r in rows[:8])
    html = (f"<html><body style='font-family:sans-serif;background:#0e1116;color:#f2f4f8'>"
            f"<h4>{league.name} 우승 확률 · Vert</h4><table>{body}</table></body></html>")
    response = HttpResponse(html)
    response.xframe_options_exempt = public
    return response


# ---------- 크리에이터 위젯 ----------
WIDGET_CACHE_SECONDS = 300  # 공개 페이지에 붙으므로 방문마다 시뮬레이션하지 않는다
WIDGET_THEMES = {'dark': ('#0e1116', '#f2f4f8'), 'light': ('#ffffff', '#0e1116')}


def _widget_rows(league):
    key = f'widget-rows:{league.id}'
    rows = cache.get(key)
    if rows is None:
        rows = _run(league, {}, [], 10000, seed=7)
        rows.sort(key=lambda r: -r['title'])
        cache.set(key, rows, WIDGET_CACHE_SECONDS)
    return rows


@xframe_options_exempt  # 다른 사이트의 iframe 에 넣는 것이 목적이다
@require_GET
def creator_widget(request, league_id):
    """?key=위젯키&theme=dark|light&team=id → 확률 표 HTML. team 이 없으면 우승 확률 상위 8팀."""
    key = request.GET.get('key', '')
    user = AppUser.objects.filter(widget_key=key).first() if key else None
    if not membership.creator_active(user):
        return HttpResponse('유효한 위젯 키가 필요합니다', status=403, content_type='text/plain; charset=utf-8')
    league = get_object_or_404(League, pk=league_id)
    rows = _widget_rows(league)
    team = request.GET.get('team')
    if team is None:
        title = f'{league.name} 우승 확률'
        body = format_html_join(
            '', '<tr><td>{}</td><td><div style="background:#2ee6a6;height:8px;width:{}px"></div></td><td>{}%</td></tr>',
            ((team_ko(r['name']), max(r['title'], 0.5) * 2, r['title']) for r in rows[:8]))
    else:
        row = next((r for r in rows if str(r['id']) == team), None)
        if row is None:
            raise Http404('팀을 찾을 수 없습니다')
        title = f"{team_ko(row['name'])} · {league.name}"
        body = format_html_join('', '<tr><td>{}</td><td>{}%</td></tr>',
                                ((label, row[k]) for k, label in (('title', '우승'), ('top', '4강'), ('relegation', '강등'))))
    background, color = WIDGET_THEMES.get(request.GET.get('theme'), WIDGET_THEMES['dark'])
    by = f'{user.channel_name} · ' if user.channel_name else ''
    return HttpResponse(format_html(
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
        '<title>{}</title></head><body style="margin:0;padding:12px;font-family:sans-serif;background:{};color:{}">'
        '<h4 style="margin:0 0 8px">{}</h4><table>{}</table><p style="font-size:11px;opacity:.6">{}Vert</p></body></html>',
        title, background, color, title, body, by))


# ---------- 경로 계산기 ----------
def _int_field(data, key, low, high):
    raw = data.get(key)
    # 불리언·소수는 int() 가 조용히 바꿔 버리므로 변환 전에 거른다
    ok = not isinstance(raw, bool) and not (isinstance(raw, float) and not raw.is_integer())
    try:
        value = int(raw) if ok else None
    except (TypeError, ValueError, OverflowError):
        value = None
    if value is None or not low <= value <= high:
        raise ValidationError({key: f'{low}~{high} 사이의 정수여야 합니다'})
    return value


def _path_params(data):
    league = get_object_or_404(League, pk=_int_field(data, 'league', 1, 2**31 - 1))
    team = get_object_or_404(Team, pk=_int_field(data, 'team', 1, 2**31 - 1), league=league)
    goal = data.get('goal')
    if not isinstance(goal, str) or goal not in pathcalc.GOALS:
        raise ValidationError({'goal': 'title/top/survive 중 하나여야 합니다'})
    return league, team, goal, _int_field(data, 'target', 1, 99), _int_field(data, 'games', 1, pathcalc.MAX_GAMES)


def _today_start():
    return timezone.now().astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)


@api_view(['POST'])
def path_calc(request, league_id):
    """{team, goal: title|top|survive, target: 1~99, games: 1~8} → 승수별 목표 달성 확률."""
    user = get_user(request)
    if not isinstance(request.data, dict):
        raise ValidationError('JSON 객체여야 합니다')
    league, team, goal, target, games = _path_params({**request.data, 'league': league_id})
    # 시뮬레이션 동안 유저 행을 잠그지 않도록, 한도는 먼저 가볍게 확인하고 계산한 뒤 잠금 안에서 다시 확인한다
    membership.require(user, 'path_runs_per_day', user.path_runs.filter(created__gte=_today_start()).count() + 1,
                       '하루 경로 계산은')
    result = pathcalc.compute(league, team, goal, target, games)
    if not result['matches']:
        raise ValidationError({'games': '남은 경기가 없어요'})  # 계산할 것이 없으면 횟수를 쓰지 않는다
    with transaction.atomic():
        user = points.lock(user)
        used = user.path_runs.filter(created__gte=_today_start()).count()
        membership.require(user, 'path_runs_per_day', used + 1, '하루 경로 계산은')
        PathRun.objects.create(user=user, league=league, team=team)
    allowed = membership.limit(user, 'path_runs_per_day')
    return Response({'team': team.id, 'goal': goal, 'target': target, 'games': len(result['matches']),
                     'remaining': None if allowed is None else max(allowed - used - 1, 0), **result})


def _saved_json(p):
    return {'id': p.id, 'league': p.league_id, 'league_name': p.league.name, 'team': p.team_id,
            'team_ko': team_ko(p.team.name), 'goal': p.goal, 'target': p.target, 'games': p.games,
            'result': p.result, 'created': p.created.isoformat()}


def _paths_json(user):
    allowed = membership.limit(user, 'path_runs_per_day')
    used = user.path_runs.filter(created__gte=_today_start()).count()
    return {'runs_remaining': None if allowed is None else max(allowed - used, 0),
            'saved_limit': membership.limit(user, 'saved_paths'),
            'saved': [_saved_json(p) for p in user.saved_paths.select_related('league', 'team')]}


def _clean_result(raw):
    """저장할 결과의 모양만 확인한다 (개인 비교용이라 값은 그대로 둔다)."""
    if not isinstance(raw, dict) or not isinstance(raw.get('rows'), list) or not 1 <= len(raw['rows']) <= pathcalc.MAX_GAMES + 1:
        raise ValidationError({'result': 'rows 가 있는 객체여야 합니다'})

    def number(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValidationError({'result': '숫자여야 합니다'})
        try:
            if not math.isfinite(float(v)):
                raise ValueError
            return float(v)
        except (ValueError, OverflowError):  # inf·nan, 너무 큰 정수
            raise ValidationError({'result': '표현할 수 있는 숫자여야 합니다'})

    rows = []
    for r in raw['rows']:
        if not isinstance(r, dict):
            raise ValidationError({'result': 'rows 는 {wins, prob} 이어야 합니다'})
        rows.append({'wins': int(number(r.get('wins'))), 'prob': number(r.get('prob'))})
    min_wins = raw.get('min_wins')
    base = raw.get('base')
    return {'base': None if base is None else number(base),
            'min_wins': None if min_wins is None else int(number(min_wins)), 'rows': rows}


@api_view(['GET', 'POST', 'DELETE'])
def saved_paths(request):
    user = get_user(request)
    if request.method == 'POST':
        if not isinstance(request.data, dict):
            raise ValidationError('JSON 객체여야 합니다')
        league, team, goal, target, games = _path_params(request.data)
        result = _clean_result(request.data.get('result'))
        with transaction.atomic():
            user = points.lock(user)
            membership.require(user, 'saved_paths', user.saved_paths.count() + 1, '저장한 경로는')
            SavedPath.objects.create(user=user, league=league, team=team, goal=goal, target=target,
                                     games=games, result=result)
    if request.method == 'DELETE':
        SavedPath.objects.filter(user=user, pk=request.query_params.get('id')).delete()
    return Response(_paths_json(user))
