import logging
import time

from django.core.management.base import BaseCommand

from community import briefing

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = '곧 시작하는 경기의 킥오프 전 브리핑 알림을 보낸다. --loop 분 을 주면 그 간격으로 반복'

    def add_arguments(self, parser):
        parser.add_argument('--loop', type=int, default=0, help='반복 간격(분)')

    def handle(self, *args, loop=0, **options):
        while True:
            try:
                self.stdout.write(f'브리핑 {briefing.send_due()}건')
            except Exception:
                if not loop:
                    raise
                log.exception('브리핑 발송 실패')  # 한 번의 실패가 반복 실행을 멈추지 않게 한다
            if not loop:
                return
            time.sleep(loop * 60)
