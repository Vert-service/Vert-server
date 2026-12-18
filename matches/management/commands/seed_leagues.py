from django.core.management.base import BaseCommand

from matches.models import League, Match, Team
from matches.demo import set_demo_dates

LEAGUES = {
    'LALIGA': ('라리가', 3, 4, 3, ['Real Madrid', 'Barcelona', 'Atletico', 'Girona', 'Athletic', 'Real Sociedad', 'Betis', 'Villarreal', 'Valencia', 'Sevilla', 'Osasuna', 'Getafe', 'Celta', 'Mallorca', 'Rayo', 'Alaves', 'Las Palmas', 'Espanyol', 'Leganes', 'Valladolid']),
    'BUNDES': ('분데스리가', 1, 4, 3, ['Bayern', 'Leverkusen', 'Dortmund', 'Leipzig', 'Stuttgart', 'Frankfurt', 'Freiburg', 'Hoffenheim', 'Wolfsburg', 'Gladbach', 'Werder', 'Mainz', 'Augsburg', 'Union Berlin', 'Heidenheim', 'St. Pauli', 'Bochum', 'Holstein Kiel']),
    'SERIEA': ('세리에A', 1, 4, 3, ['Inter', 'Napoli', 'Juventus', 'Milan', 'Atalanta', 'Roma', 'Lazio', 'Fiorentina', 'Bologna', 'Torino', 'Udinese', 'Genoa', 'Monza', 'Verona', 'Lecce', 'Cagliari', 'Empoli', 'Parma', 'Como', 'Venezia']),
    'KLEAGUE': ('K리그1', 1, 3, 2, ['울산', '전북', '포항', '서울', '인천', '대전', '광주', '강원', '제주', '수원FC', '대구', '김천']),
}


def _short(name, used):
    base = ''.join(c for c in name.upper() if c.isalnum())[:3] or 'TMS'
    s, i = base, 1
    while s in used:
        i += 1
        s = f'{base[:2]}{i}'
    used.add(s)
    return s


class Command(BaseCommand):
    help = '라리가/분데스/세리에A/K리그 데모 시즌 생성 (EPL은 seed_demo)'

    def handle(self, *a, **o):
        for code, (name, champ, top, rel, teams) in LEAGUES.items():
            League.objects.filter(code=code).delete()
            lg = League.objects.create(code=code, name=name, season='2026/27',
                                       champion_spots=champ, top_spots=top, relegation_spots=rel)
            n, used, objs = len(teams), set(), []
            for i, tn in enumerate(teams):  # 순위순 → 전력/승점 계산
                strength = 1 - i / (n - 1)
                objs.append(Team.objects.create(
                    league=lg, name=tn, short_name=_short(tn, used),
                    attack=round(0.8 + 0.65 * strength, 2), defense=round(1.2 - 0.5 * strength, 2),
                    points=int(15 + 45 * strength), goal_diff=int((strength - 0.5) * 30),
                    goals_for=int(20 + 30 * strength)))
            ids = list(range(n if n % 2 == 0 else n - 1))
            arr, rounds = ids[:], []
            for r in range(len(ids) - 1):
                rounds.append([(arr[i], arr[-1 - i]) for i in range(len(ids) // 2)])
                arr = [arr[0]] + [arr[-1]] + arr[1:-1]
            for r, pairs in enumerate(rounds[:8], 1):
                for h, aw in pairs:
                    if r % 2 == 0:
                        h, aw = aw, h
                    Match.objects.create(league=lg, round=r, home=objs[h], away=objs[aw])
            set_demo_dates(lg)
            self.stdout.write(f'{code}: {n} teams')
