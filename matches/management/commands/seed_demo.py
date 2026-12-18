import itertools

from django.core.management.base import BaseCommand

from matches.models import League, Match, Team, TeamModifier
from matches.demo import set_demo_dates

# (이름, 약칭, 공격, 수비약점, 현재 승점)
TEAMS = [
    ('Man City', 'MCI', 1.45, 0.72, 58), ('Arsenal', 'ARS', 1.40, 0.70, 60),
    ('Liverpool', 'LIV', 1.38, 0.78, 57), ('Chelsea', 'CHE', 1.20, 0.90, 46),
    ('Tottenham', 'TOT', 1.25, 1.00, 44), ('Man United', 'MUN', 1.10, 0.95, 42),
    ('Newcastle', 'NEW', 1.18, 0.88, 45), ('Aston Villa', 'AVL', 1.15, 0.92, 47),
    ('Brighton', 'BHA', 1.08, 1.00, 38), ('West Ham', 'WHU', 1.00, 1.05, 34),
    ('Fulham', 'FUL', 0.98, 1.00, 36), ('Brentford', 'BRE', 1.02, 1.02, 35),
    ('Crystal Palace', 'CRY', 0.95, 0.98, 33), ('Wolves', 'WOL', 0.90, 1.08, 28),
    ('Everton', 'EVE', 0.85, 1.00, 29), ('Bournemouth', 'BOU', 0.98, 1.10, 31),
    ('Nottm Forest', 'NFO', 0.88, 1.05, 27), ('Leicester', 'LEI', 0.90, 1.15, 22),
    ('Ipswich', 'IPS', 0.80, 1.20, 18), ('Southampton', 'SOU', 0.75, 1.25, 14),
]


class Command(BaseCommand):
    help = '데모용 EPL 시즌 데이터 생성 (남은 라운드 8개)'

    def handle(self, *args, **opts):
        League.objects.filter(code='EPL').delete()
        league = League.objects.create(code='EPL', name='프리미어리그', season='2026/27')
        teams = [Team.objects.create(league=league, name=n, short_name=s, attack=a, defense=d,
                                     points=p, goal_diff=int((p - 30) * 0.8), goals_for=p + 10)
                 for n, s, a, d, p in TEAMS]
        # 서클 메서드 라운드로빈에서 8라운드를 남은 경기로 사용
        ids = list(range(len(teams)))
        rounds = []
        arr = ids[:]
        for r in range(len(ids) - 1):
            rounds.append([(arr[i], arr[-1 - i]) for i in range(len(ids) // 2)])
            arr = [arr[0]] + [arr[-1]] + arr[1:-1]
        for r, pairs in enumerate(rounds[:8], start=1):
            for h, a in pairs:
                if r % 2 == 0:
                    h, a = a, h
                Match.objects.create(league=league, round=r, home=teams[h], away=teams[a])
        by = {t.short_name: t for t in teams}
        TeamModifier.objects.create(league=league, key='mci_key_injury', team=by['MCI'],
                                    label='맨시티 핵심 공격수 6주 아웃', attack_mult=0.85, defense_mult=1.0)
        TeamModifier.objects.create(league=league, key='ars_def_injury', team=by['ARS'],
                                    label='아스널 핵심 수비수 부상', attack_mult=1.0, defense_mult=1.12)
        TeamModifier.objects.create(league=league, key='tot_star_leave', team=by['TOT'],
                                    label='토트넘 에이스 이적', attack_mult=0.88, defense_mult=1.0)
        self.stdout.write(self.style.SUCCESS(f'seeded: {len(teams)} teams, {Match.objects.count()} fixtures'))
        set_demo_dates(league)
