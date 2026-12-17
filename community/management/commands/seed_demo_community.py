import random

from django.core.management.base import BaseCommand

from community.models import AppUser, Prediction
from matches.models import League, Team
from matches.views import _run


class Command(BaseCommand):
    help = '[데모 전용] 가상 유저 60명과 예측 생성 (nickname 접두사 demo_)'

    def handle(self, *a, **o):
        random.seed(1)
        lg = League.objects.get(code='EPL')
        AppUser.objects.filter(nickname__startswith='demo_').delete()
        ai = {r['id']: r['title'] for r in _run(lg, {}, [], 5000, seed=7)}
        teams = list(Team.objects.filter(league=lg))
        for i in range(60):
            fav = random.choice(teams)
            u = AppUser.objects.create(device_id=f'demo-device-{i:04d}', nickname=f'demo_{i}', favorite_team=fav)
            # 팬은 자기 팀 우승을 AI보다 높게 보는 경향 (김칫국)
            conf = max(1, min(95, int(ai[fav.id] + random.randint(5, 30))))
            Prediction.objects.create(user=u, league=lg, team=fav, kind='champion',
                                      confidence=conf, stake=100, ai_prob=ai[fav.id])
        self.stdout.write('demo community seeded')
