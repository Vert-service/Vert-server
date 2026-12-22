from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from community.models import AppUser
from community.services import new_api_key, new_widget_key


class Command(BaseCommand):
    help = '크리에이터 이용권 지급·회수 (결제 연동 전 수동 운영용)'

    def add_arguments(self, parser):
        parser.add_argument('device_id')
        parser.add_argument('--days', type=int, help='이용 기간. 없으면 기간 제한 없음')
        parser.add_argument('--revoke', action='store_true')

    def handle(self, *a, device_id, days, revoke, **o):
        u = AppUser.objects.get(device_id=device_id)
        u.creator = not revoke
        u.creator_expires = timezone.now() + timedelta(days=days) if days and not revoke else None
        if not revoke:
            u.api_key = u.api_key or new_api_key()
            u.widget_key = u.widget_key or new_widget_key()
        u.save(update_fields=['creator', 'creator_expires', 'api_key', 'widget_key'])
        self.stdout.write(f'{u.nickname} → 크리에이터 회수' if revoke else f'{u.nickname} → 크리에이터, widget_key={u.widget_key}')
