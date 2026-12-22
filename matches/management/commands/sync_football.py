import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from community.services import notify_match_result
from matches import sync, timeline
from matches.models import League, Match
from matches.providers import football_data
from matches.views import _run


def _rows(league):
    return {r['id']: {'title': r['title'], 'top': r['top'], 'relegation': r['relegation']}
            for r in _run(league, {}, [], 3000, seed=7)}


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
                data = football_data.fetch(league.code, key)
                # 정산이 실패하면 경기 상태도 되돌려, 다음 실행에서 다시 처리한다
                with transaction.atomic():
                    # 새로 끝난 경기가 있을 때만 경기 전 확률을 계산한다 (시뮬레이션 비용)
                    open_ids = set(Match.objects.filter(league=league).exclude(status='finished')
                                   .values_list('external_id', flat=True))
                    before = _rows(league) if any(
                        m['status'] == 'finished' and m['id'] in open_ids for m in data['matches']) else None
                    finished = sync.apply(league, data)
                    if finished:
                        after = _rows(league)
                        probs = {t: row['title'] for t, row in after.items()}
                        # 여러 경기가 한 번에 끝나면 경기별 변동을 알 수 없으므로 확률 변동은 생략한다
                        change = (before, after) if before and len(finished) == 1 else None
                        for match in finished:
                            notify_match_result(match, probs, change=change, rows=after)
                        timeline.record_safely(league)
            except Exception as e:  # 한 리그의 실패가 반복 실행을 멈추지 않게 한다
                league.refresh_from_db()
                self.stderr.write(f'{league.code}: 반영 실패 ({e!r})')
                continue
            self.stdout.write(f'{league.code}: 반영 완료, 새 결과 {len(finished)}경기')
