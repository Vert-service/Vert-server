"""랭킹은 매일 낮 12시(KST)에 한 번 새로 만든다."""
from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone

from matches.dates import KST

from .models import AppUser, RankingSnapshot
from .services import TIERS


def current_day():
    """12시 전에는 어제 순위를 보여 준다."""
    return (timezone.now().astimezone(KST) - timedelta(hours=12)).date()


def build():
    active = AppUser.objects.filter(Q(predictions__isnull=False) | Q(match_predictions__isnull=False)
                                    | Q(point_logs__isnull=False)).distinct()
    users = AppUser.objects.filter(pk__in=active).annotate(
        champion_done=Count('predictions', filter=Q(predictions__settled=True), distinct=True),
        champion_hits=Count('predictions', filter=Q(predictions__correct=True), distinct=True),
        match_done=Count('match_predictions', filter=Q(match_predictions__correct__isnull=False), distinct=True),
        match_hits=Count('match_predictions', filter=Q(match_predictions__correct=True), distinct=True))
    rows = []
    for u in users:
        settled, hits = u.champion_done + u.match_done, u.champion_hits + u.match_hits  # user_stats 와 같은 기준
        rate = round(hits / settled * 100, 1) if settled else None
        tier = next(name for th, name in TIERS if rate >= th) if settled else '미평가'
        rows.append({'nickname': u.nickname, 'points': u.points, 'badge': u.badge, 'settled': settled, 'hits': hits,
                     'hit_rate': rate, 'tier': tier})
    rows.sort(key=lambda r: (-r['points'], -(r['hit_rate'] or 0)))
    return rows[:50]


def latest():
    day = current_day()
    snapshot = RankingSnapshot.objects.filter(day=day).first()
    if not snapshot:
        snapshot, _ = RankingSnapshot.objects.get_or_create(day=day, defaults={'rows': build()})
    return snapshot.rows
