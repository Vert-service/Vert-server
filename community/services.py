import random

from django.db import transaction
from rest_framework.exceptions import AuthenticationFailed

from .models import AppUser, Prediction

TIERS = [(70, '인간 옵타'), (50, '축구 도사'), (30, '평범한 팬'), (0, '축알못')]


def get_user(request):
    did = request.headers.get('X-Device-Id', '').strip()
    if len(did) < 8:
        raise AuthenticationFailed('X-Device-Id header required')
    user, _ = AppUser.objects.get_or_create(
        device_id=did, defaults={'nickname': f'팬#{random.randint(1000, 9999)}'})
    return user


def user_stats(user):
    done = user.predictions.filter(settled=True)
    total = done.count()
    hits = done.filter(correct=True).count()
    rate = round(hits / total * 100, 1) if total else None
    tier = '미평가'
    if total:
        tier = next(name for th, name in TIERS if rate >= th)
    return {'settled': total, 'hits': hits, 'hit_rate': rate, 'tier': tier}


def user_json(user):
    return {'id': user.id, 'nickname': user.nickname, 'points': user.points,
            'favorite_team_id': user.favorite_team_id, **user_stats(user)}


@transaction.atomic
def settle(league, champion_team, top_team_ids):
    """시즌 종료 정산. 적중 시 stake * (100 / AI확률) 배당(최대 20배), 실패 시 stake 차감."""
    for p in Prediction.objects.select_for_update().filter(league=league, settled=False):
        p.correct = (p.team_id == champion_team.id) if p.kind == 'champion' else p.team_id in top_team_ids
        mult = min(20.0, 100 / max(p.ai_prob, 2.0))
        p.payout = round(p.stake * (mult - 1)) if p.correct else -p.stake
        p.settled = True
        p.save()
        p.user.points += p.payout
        p.user.save()
