"""스토어 구독(RevenueCat). 상태는 항상 RevenueCat 에서 다시 읽어 반영한다."""
import json
import logging
import uuid
from urllib.parse import quote
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import membership
from .models import AppUser

API = 'https://api.revenuecat.com/v1/subscribers/'
logger = logging.getLogger(__name__)


class StoreError(Exception):
    pass


def store_id(user):
    """RevenueCat 에 넘기는 유저 식별자. 인증에 쓰는 device_id 는 밖으로 보내지 않는다."""
    if not user.store_id:
        # 동시에 처음 조회해도 하나만 정해지게, 비어 있을 때만 쓰고 다시 읽는다
        AppUser.objects.filter(pk=user.pk, store_id='').update(store_id=f'vert-{uuid.uuid4().hex}')
        user.refresh_from_db(fields=['store_id'])
    return user.store_id


def _fetch(app_user_id):
    key = settings.REVENUECAT_SECRET_KEY
    if not key:
        raise StoreError('REVENUECAT_SECRET_KEY 없음')
    request = Request(API + quote(app_user_id, safe=''), headers={'Authorization': f'Bearer {key}'})
    try:
        with urlopen(request, timeout=10) as response:
            return json.load(response)['subscriber']['entitlements']
    except Exception as e:
        logger.warning('RevenueCat 조회 실패: %s', type(e).__name__)
        raise StoreError('RevenueCat 조회 실패') from e


def _active(entitlement):
    """(이용 중인지, 만료 시각). 만료 시각이 없으면 기간 제한 없음. 결제 유예 기간도 이용 중으로 본다."""
    if not entitlement:
        return False, None
    if not entitlement.get('expires_date'):
        return True, None
    end = max(parse_datetime(v) for v in (entitlement['expires_date'], entitlement.get('grace_period_expires_date')) if v)
    return (True, end) if end > timezone.now() else (False, None)


def refresh(user):
    """구매 이용권 필드를 현재 구독 상태로 맞춘다. 관리자·포인트 지급분(plan, creator)은 건드리지 않는다."""
    from .services import new_api_key, new_widget_key  # 순환 참조 방지

    entitlements = _fetch(store_id(user))
    user.store_plan, user.store_plan_expires = membership.FREE, None
    for plan in (membership.PRO, membership.PLUS):
        active, end = _active(entitlements.get(plan))
        if active:
            user.store_plan, user.store_plan_expires = plan, end
            break
    user.store_creator, user.store_creator_expires = _active(entitlements.get('creator'))
    fields = ['store_plan', 'store_plan_expires', 'store_creator', 'store_creator_expires']
    if (user.store_plan == membership.PRO or user.store_creator) and not user.api_key:
        user.api_key = new_api_key()
        fields.append('api_key')
    if user.store_creator and not user.widget_key:
        user.widget_key = new_widget_key()
        fields.append('widget_key')
    user.save(update_fields=fields)
