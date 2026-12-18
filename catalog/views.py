import logging
import urllib.error

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import wikidata
from .models import SPORTS, CatalogLeague, Club, Player

PAGE = 50
log = logging.getLogger(__name__)


def _search(qs, request):
    q = request.query_params.get('q', '').strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(name_en__icontains=q))
    try:
        page = max(1, int(request.query_params.get('page', 1)))
    except ValueError:
        page = 1
    rows = list(qs[(page - 1) * PAGE:page * PAGE + 1])
    return rows[:PAGE], len(rows) > PAGE


def league_json(league):
    return {'id': league.id, 'sport': league.sport, 'name': league.name, 'country': league.country,
            'sim_code': league.sim_code}


@api_view(['GET'])
def sports(request):
    counts = dict(CatalogLeague.objects.values_list('sport').annotate(n=Count('id')))
    return Response([{'code': c, 'name': n, 'leagues': counts.get(c, 0)} for c, n in SPORTS])


@api_view(['GET'])
def leagues(request):
    qs = CatalogLeague.objects.filter(sport=request.query_params.get('sport', 'football'))
    q = request.query_params.get('q', '').strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(name_en__icontains=q) | Q(country__icontains=q))
    try:
        page = max(1, int(request.query_params.get('page', 1)))
    except ValueError:
        page = 1
    rows = list(qs.order_by('-rank', 'name', 'pk')[(page - 1) * PAGE:page * PAGE + 1])
    return Response({'results': [league_json(x) for x in rows[:PAGE]], 'has_more': len(rows) > PAGE})


@api_view(['GET'])
def clubs(request, league_id):
    league = get_object_or_404(CatalogLeague, pk=league_id)
    rows, more = _search(league.clubs.order_by('-rank', 'name', 'pk'), request)
    return Response({'results': [{'id': c.id, 'name': c.name} for c in rows], 'has_more': more})


def fetch_players(club):
    """처음 조회하는 구단만 Wikidata 에서 가져와 캐시. 실패하면 다음에 다시 시도."""
    if club.players_fetched:
        return True
    try:
        rows = wikidata.players(club.qid)
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        log.warning('player fetch failed for %s', club.qid, exc_info=True)
        return False
    Player.objects.bulk_create([
        Player(qid=wikidata.qid(r['p']), name=(r.get('p_ko') or r.get('p_en'))[:200],
               name_en=r.get('p_en', '')[:200], rank=int(r.get('sl', 0)), club=club)
        for r in rows if wikidata.qid(r['p']) and (r.get('p_ko') or r.get('p_en'))
    ], ignore_conflicts=True)
    club.players_fetched = True
    club.save(update_fields=['players_fetched'])
    return True


@api_view(['GET'])
def players(request, club_id):
    club = get_object_or_404(Club, pk=club_id)
    if not fetch_players(club):
        return Response({'detail': '선수 목록을 가져오지 못했습니다. 잠시 후 다시 시도해 주세요.'}, status=503)
    rows, more = _search(club.players.order_by('-rank', 'name', 'pk'), request)
    return Response({'results': [{'id': p.id, 'name': p.name} for p in rows], 'has_more': more})
