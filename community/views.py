from collections import defaultdict

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from matches.models import League, Match, Team
from matches.names import team_ko
from matches.views import _run

from .models import AlertRule, AppUser, DeviceToken, MatchPrediction, Notification, Prediction
from .services import check_alerts, get_user, user_json, user_stats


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
        if not (1 <= conf <= 99) or stake < 10 or stake > user.points:
            return Response({'detail': '신뢰도(1~99) 또는 포인트가 올바르지 않습니다'}, status=400)
        team = Team.objects.get(pk=d['team'], league=league)
        probs = {r['id']: r for r in _run(league, {}, [], 3000, seed=7)}
        ai = probs[team.id]['title'] if kind == 'champion' else probs[team.id]['top']
        Prediction.objects.update_or_create(
            user=user, league=league, team=team, kind=kind,
            defaults={'confidence': conf, 'stake': stake, 'ai_prob': ai},
            create_defaults={'confidence': conf, 'stake': stake, 'ai_prob': ai})
    qs = Prediction.objects.filter(user=user, league=league).select_related('team')
    return Response([{'id': p.id, 'team': p.team.name, 'team_ko': team_ko(p.team.name), 'team_id': p.team_id, 'kind': p.kind,
                      'confidence': p.confidence, 'stake': p.stake, 'ai_prob': p.ai_prob,
                      'settled': p.settled, 'correct': p.correct, 'payout': p.payout} for p in qs])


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
    """김칫국 지수: 팬들이 자기 팀 우승 확률을 AI 대비 얼마나 높게 보는지(%p)."""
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
    rows = []
    for u in AppUser.objects.all():
        s = user_stats(u)
        if s['settled']:
            rows.append({'nickname': u.nickname, 'points': u.points, **s})
    rows.sort(key=lambda r: (-r['hit_rate'], -r['points']))
    return Response(rows[:50])


@api_view(['GET', 'POST', 'DELETE'])
def alert_rules(request):
    user = get_user(request)
    if request.method == 'POST':
        d = request.data
        if d.get('kind') not in ('title_over', 'upset_kickoff'):
            return Response({'detail': 'invalid kind'}, status=400)
        league = League.objects.get(pk=d['league'])
        AlertRule.objects.create(user=user, league=league, kind=d['kind'], team_id=d.get('team'),
                                 threshold=float(d['threshold']))
    if request.method == 'DELETE':
        AlertRule.objects.filter(user=user, pk=request.query_params.get('id')).delete()
    return Response([{'id': r.id, 'kind': r.kind, 'team': r.team.name if r.team else None,
                      'team_ko': team_ko(r.team.name) if r.team else None,
                      'threshold': r.threshold} for r in user.rules.select_related('team')])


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
    if request.method == 'POST':
        pick, match_id = request.data.get('pick'), request.data.get('match')
        if pick not in MatchPrediction.PICKS or type(match_id) is not int:
            return Response({'detail': 'match, pick(H/D/A)이 필요합니다'}, status=400)
        match = get_object_or_404(Match, pk=match_id, league=league)
        if match.status != 'scheduled' or match.played:
            return Response({'detail': '시작 전 경기만 예측할 수 있습니다'}, status=400)
        MatchPrediction.objects.update_or_create(user=user, match=match, defaults={'pick': pick})
    picks = {p.match_id: p for p in MatchPrediction.objects.filter(user=user, match__league=league)}
    qs = Match.objects.filter(league=league, played=False, status='scheduled').select_related('home', 'away')[:20]
    return Response([{'id': m.id, 'round': m.round, 'home': m.home.name, 'away': m.away.name,
                      'home_ko': team_ko(m.home.name), 'away_ko': team_ko(m.away.name),
                      'pick': picks[m.id].pick if m.id in picks else None} for m in qs])


# ---------- Pro ----------
def _pro_user(request):
    key = request.headers.get('X-Api-Key') or request.query_params.get('key', '')
    user = AppUser.objects.filter(api_key=key, plan='pro').first() if key else None
    if not user:
        raise PermissionDenied('유효한 Pro API 키가 필요합니다')
    return user


@api_view(['GET'])
def pro_status(request):
    user = get_user(request)
    return Response({'plan': user.plan, 'api_key': user.api_key if user.plan == 'pro' else None})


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
    """임베드 위젯 (iframe용 HTML)."""
    from django.http import HttpResponse
    _pro_user(request)
    league = League.objects.get(pk=league_id)
    rows = _run(league, {}, [], 10000, seed=7)
    rows.sort(key=lambda r: -r['title'])
    body = ''.join(
        f"<tr><td>{r['name']}</td><td><div style='background:#2ee6a6;height:8px;width:{max(r['title'], 0.5) * 2}px'></div></td>"
        f"<td>{r['title']}%</td></tr>" for r in rows[:8])
    html = (f"<html><body style='font-family:sans-serif;background:#0e1116;color:#f2f4f8'>"
            f"<h4>{league.name} 우승 확률 · Vert</h4><table>{body}</table></body></html>")
    return HttpResponse(html)
