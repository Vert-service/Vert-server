import time
import urllib.error

from django.core.management.base import BaseCommand
from django.db import transaction

from catalog import wikidata
from catalog.models import CatalogLeague, Club


class Command(BaseCommand):
    help = 'Wikidata 에서 종목별 리그·구단 목록을 가져온다 (재실행 시 갱신)'

    def add_arguments(self, parser):
        parser.add_argument('--sport', choices=list(wikidata.SPORT_QIDS), action='append')

    def handle(self, *args, sport=None, **options):
        for code in sport or wikidata.SPORT_QIDS:
            self._leagues(code)
            self._clubs(code)

    @transaction.atomic
    def _leagues(self, sport):
        items = {}
        for r in wikidata.leagues(sport):
            q = wikidata.qid(r['l'])
            name = r.get('l_ko') or r.get('l_en')
            if not q or not name:
                continue
            items[q] = dict(sport=sport, name=name[:200], name_en=r.get('l_en', '')[:200],
                            country=(r.get('c_ko') or r.get('c_en') or '')[:100], rank=int(r.get('sl', 0)),
                            sim_code=wikidata.SIM_LEAGUES.get(q, ''))
        for q, values in items.items():
            # 여러 종목에 걸친 리그는 처음 등록된 종목을 유지
            updates = {k: v for k, v in values.items() if k != 'sport'}
            CatalogLeague.objects.update_or_create(qid=q, defaults=updates, create_defaults=values)
        self.stdout.write(f'{sport}: 리그 {len(items)}개')

    def _fetch_clubs(self, qids, size=100):
        failed = 0
        for i in range(0, len(qids), size):
            chunk = qids[i:i + size]
            for attempt in range(3):
                try:
                    yield from wikidata.clubs(chunk)
                    break
                except (urllib.error.URLError, TimeoutError, ValueError):
                    time.sleep(5 * (attempt + 1))
            else:
                failed += 1
        if failed:
            self.stderr.write(f'구단 조회 실패 묶음 {failed}개 (다시 실행하면 보충됩니다)')

    @transaction.atomic
    def _clubs(self, sport):
        league_ids = dict(CatalogLeague.objects.filter(sport=sport).values_list('qid', 'id'))
        items, links = {}, set()
        for r in self._fetch_clubs(list(league_ids)):
            q, lq = wikidata.qid(r['c']), wikidata.qid(r['l'])
            name = r.get('c_ko') or r.get('c_en')
            if not q or not name or lq not in league_ids:
                continue
            items[q] = dict(name=name[:200], name_en=r.get('c_en', '')[:200], rank=int(r.get('sl', 0)))
            links.add((q, league_ids[lq]))
        existing = {c.qid: c for c in Club.objects.filter(qid__in=items)}
        Club.objects.bulk_create([Club(qid=q, **v) for q, v in items.items() if q not in existing], batch_size=500)
        ids = dict(Club.objects.filter(qid__in=items).values_list('qid', 'id'))
        through = Club.leagues.through
        through.objects.bulk_create([through(club_id=ids[q], catalogleague_id=lid) for q, lid in links],
                                    batch_size=1000, ignore_conflicts=True)
        self.stdout.write(f'{sport}: 구단 {len(items)}개')
