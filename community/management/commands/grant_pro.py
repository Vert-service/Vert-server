from django.core.management.base import BaseCommand

from community.models import AppUser
from community.services import new_api_key


class Command(BaseCommand):
    help = '유저를 Pro로 승급하고 API 키 발급 (결제 연동 전 수동 운영용)'

    def add_arguments(self, parser):
        parser.add_argument('device_id')

    def handle(self, *a, device_id, **o):
        u = AppUser.objects.get(device_id=device_id)
        u.plan, u.api_key = 'pro', u.api_key or new_api_key()
        u.plan_expires = None
        u.save()
        self.stdout.write(f'{u.nickname} → pro, key={u.api_key}')
