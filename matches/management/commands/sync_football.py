import time
import urllib.error

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from community.services import notify_match_result
from matches import sync
from matches.models import League
from matches.providers import football_data
from matches.views import _run


class Command(BaseCommand):
    help = '실제 순위·일정·결과를 가져온다. --loop 분 을 주면 그 간격으로 반복'

    def add_arguments(self, parser):
        parser.add_argument('--loop', type=int, default=0, help='반복 간격(분)')

    def handle(self, *args, loop=0, **options):
        key = settings.FOOTBALL_DATA_API_KEY
        if not key:
            raise CommandError('.env 의 FOOTBALL_DATA_API_KEY 를 입력해 주세요')
        while True:
            self._sync(key)
            if not loop:
                return
            time.sleep(max(loop, 2) * 60)  # 무료 플랜 호출 제한(분당 10회)

    def _sync(self, key):
        for league in League.objects.filter(code__in=football_data.CODES):
            try:
                finished = sync.apply(league, football_data.fetch(league.code, key))
            except (urllib.error.URLError, OSError, ValueError, KeyError, StopIteration) as e:
                self.stderr.write(f'{league.code}: 가져오기 실패 ({e})')
                continue
            if finished:
                probs = {r['id']: r['title'] for r in _run(league, {}, [], 3000, seed=7)}
                for match in finished:
                    notify_match_result(match, probs)
            self.stdout.write(f'{league.code}: 반영 완료, 새 결과 {len(finished)}경기')
