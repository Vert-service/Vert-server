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

    def _fetch_clubs(self, qids, fetched, size=100):
        """조회에 성공한 리그 QID 는 fetched 에 담는다."""
        failed = 0
        for i in range(0, len(qids), size):
            chunk = qids[i:i + size]
            for attempt in range(3):
                try:
                    yield from wikidata.clubs(chunk)
                    fetched.update(chunk)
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
        items, links, fetched = {}, set(), set()
        for r in self._fetch_clubs(list(league_ids), fetched):
            q, lq = wikidata.qid(r['c']), wikidata.qid(r['l'])
            if not q or lq not in league_ids:
                continue
            links.add((q, league_ids[lq]))
            name = r.get('c_ko') or r.get('c_en')
            if name:
                items[q] = dict(name=name[:200], name_en=r.get('c_en', '')[:200], rank=int(r.get('sl', 0)))
        existing = {c.qid: c for c in Club.objects.filter(qid__in=items)}
        Club.objects.bulk_create([Club(qid=q, **v) for q, v in items.items() if q not in existing], batch_size=500)
        for q, club in existing.items():
            for field, value in items[q].items():
                setattr(club, field, value)
        Club.objects.bulk_update(existing.values(), ['name', 'name_en', 'rank'], batch_size=500)
        ids = dict(Club.objects.filter(qid__in={q for q, _ in links}).values_list('qid', 'id'))
        through = Club.leagues.through
        # 조회에 성공한 리그만 정리한다 (실패한 묶음과 다른 종목의 연결은 유지)
        stored = through.objects.filter(catalogleague_id__in=[league_ids[q] for q in fetched])
        stale = [pk for pk, q, lid in stored.values_list('id', 'club__qid', 'catalogleague_id')
                 if (q, lid) not in links]
        through.objects.filter(id__in=stale).delete()
        through.objects.bulk_create([through(club_id=ids[q], catalogleague_id=lid) for q, lid in links if q in ids],
                                    batch_size=1000, ignore_conflicts=True)
        self.stdout.write(f'{sport}: 구단 {len(items)}개')
