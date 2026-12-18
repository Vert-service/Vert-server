from django.core.management.base import BaseCommand

from community import ranking


class Command(BaseCommand):
    help = '낮 12시에 cron 으로 실행해 랭킹을 만든다 (실행하지 않아도 12시 이후 첫 조회 때 생성)'

    def handle(self, *args, **options):
        self.stdout.write(f'{len(ranking.latest())}명')
