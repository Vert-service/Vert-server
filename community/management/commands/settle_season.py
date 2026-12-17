from django.core.management.base import BaseCommand

from community.services import settle
from matches.models import League, Team


class Command(BaseCommand):
    help = '시즌 종료 정산: settle_season EPL ARS --top MCI,ARS,LIV,CHE'

    def add_arguments(self, parser):
        parser.add_argument('league')
        parser.add_argument('champion')
        parser.add_argument('--top', default='')

    def handle(self, *a, league, champion, top, **o):
        lg = League.objects.get(code=league)
        champ = Team.objects.get(league=lg, short_name=champion)
        ids = set(Team.objects.filter(league=lg, short_name__in=[s for s in top.split(',') if s]).values_list('id', flat=True))
        ids.add(champ.id)
        settle(lg, champ, ids)
        self.stdout.write('settled')
