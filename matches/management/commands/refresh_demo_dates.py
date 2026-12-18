from django.core.management.base import BaseCommand

from matches.demo import set_demo_dates


class Command(BaseCommand):
    help = '데모 경기의 날짜를 오늘 기준으로 다시 잡는다 (실데이터를 받은 리그는 제외)'

    def handle(self, *args, **options):
        self.stdout.write(f'{set_demo_dates()}경기 날짜 설정')
