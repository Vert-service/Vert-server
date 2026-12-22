from django.core.management.base import BaseCommand

from matches import timeline
from matches.models import League


class Command(BaseCommand):
    help = '지난 라운드의 확률 타임라인을 되돌려 계산해 채운다 (실제 기록은 건드리지 않는다)'

    def add_arguments(self, parser):
        parser.add_argument('codes', nargs='*', help='리그 코드 (없으면 전체)')

    def handle(self, *args, codes=(), **options):
        leagues = League.objects.filter(code__in=codes) if codes else League.objects.all()
        for league in leagues:
            self.stdout.write(f'{league.code}: {timeline.backfill(league)}개 라운드 계산')
