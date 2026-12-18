"""포인트 적립·사용. 현금 가치는 없고 앱 안에서만 쓴다."""
from datetime import timedelta

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from matches.dates import KST

from . import membership
from .models import AppUser, PointLog

CHECKIN, STREAK_DAYS, STREAK_BONUS, HIT_REWARD = 50, 7, 300, 100
SHOP = {
    'plus_1d': {'name': '플러스 1일 이용권', 'cost': 300, 'plan': membership.PLUS, 'days': 1},
    'plus_7d': {'name': '플러스 7일 이용권', 'cost': 1500, 'plan': membership.PLUS, 'days': 7},
    'pro_1d': {'name': '프로 1일 이용권', 'cost': 700, 'plan': membership.PRO, 'days': 1},
    'pro_7d': {'name': '프로 7일 이용권', 'cost': 3500, 'plan': membership.PRO, 'days': 7},
    'badge_seer': {'name': '칭호: 예언가', 'cost': 1000, 'badge': '예언가'},
    'badge_tactician': {'name': '칭호: 전술가', 'cost': 3000, 'badge': '전술가'},
    'badge_legend': {'name': '칭호: 전설', 'cost': 10000, 'badge': '전설'},
}


def lock(user):
    """트랜잭션 안에서 유저 행을 잠근다. 사용량 확인과 기록은 이 잠금을 잡고 한다."""
    return AppUser.objects.select_for_update().get(pk=user.pk)


def add(user, amount, reason):
    AppUser.objects.filter(pk=user.pk).update(points=F('points') + amount)
    user.refresh_from_db(fields=['points'])
    PointLog.objects.create(user=user, amount=amount, reason=reason)


def reward(user, amount, reason):
    """적립 보상은 멤버쉽 배율을 곱한다."""
    value = round(amount * membership.limit(user, 'point_rate'))
    add(user, value, reason)
    return value


def available(user):
    """정산 전 베팅에 걸린 포인트는 쓸 수 없다."""
    staked = user.predictions.filter(settled=False).aggregate(total=Sum('stake'))['total'] or 0
    return user.points - staked


def today():
    return timezone.now().astimezone(KST).date()


@transaction.atomic
def check_in(user):
    user = AppUser.objects.select_for_update().get(pk=user.pk)
    day = today()
    if user.last_checkin == day:
        raise ValidationError({'detail': '오늘은 이미 출석했어요'})
    user.streak = user.streak + 1 if user.last_checkin == day - timedelta(days=1) else 1
    user.last_checkin = day
    user.save(update_fields=['streak', 'last_checkin'])
    earned = reward(user, CHECKIN, '출석')
    if user.streak % STREAK_DAYS == 0:
        earned += reward(user, STREAK_BONUS, f'{user.streak}일 연속 출석')
    return user, earned


@transaction.atomic
def redeem(user, key):
    item = SHOP.get(key) if isinstance(key, str) else None
    if not item:
        raise ValidationError({'detail': '없는 상품이에요'})
    user = AppUser.objects.select_for_update().get(pk=user.pk)
    if 'badge' in item:
        if item['badge'] in user.badges:
            user.badge = item['badge']  # 이미 산 칭호는 다시 착용만
            user.save(update_fields=['badge'])
            return user
    else:
        current = membership.plan_of(user)
        if current != membership.FREE and not user.plan_expires:
            raise ValidationError({'detail': '기간 제한 없는 멤버쉽을 이용 중이에요'})
        if membership.RANK[current] > membership.RANK[item['plan']]:
            raise ValidationError({'detail': '더 높은 멤버쉽을 이용 중이에요'})
    if available(user) < item['cost']:
        raise ValidationError({'detail': '포인트가 부족해요'})
    add(user, -item['cost'], item['name'])
    if 'badge' in item:
        user.badges, user.badge = [*user.badges, item['badge']], item['badge']
        user.save(update_fields=['badges', 'badge'])
    else:
        start = user.plan_expires if membership.plan_of(user) == item['plan'] else timezone.now()
        user.plan, user.plan_expires = item['plan'], start + timedelta(days=item['days'])
        fields = ['plan', 'plan_expires']
        if user.plan == membership.PRO and not user.api_key:
            from .services import new_api_key  # 순환 참조 방지
            user.api_key = new_api_key()
            fields.append('api_key')
        user.save(update_fields=fields)
    return user
