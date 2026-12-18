"""Wikidata SPARQL 조회. 개인정보를 보내지 않고 공개 데이터만 읽는다."""
import http.client
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request

import certifi

ENDPOINT = 'https://query.wikidata.org/sparql'
USER_AGENT = 'VertCatalogImporter/1.0'
SPORT_QIDS = {'football': 'Q2736', 'baseball': 'Q5369', 'basketball': 'Q5372', 'volleyball': 'Q1734'}
# Wikidata 리그 QID → 시뮬레이션 리그 코드
SIM_LEAGUES = {'Q9448': 'EPL', 'Q324867': 'LALIGA', 'Q82595': 'BUNDES', 'Q15804': 'SERIEA', 'Q2386334': 'KLEAGUE'}


def query(sparql, timeout=90):
    data = urllib.parse.urlencode({'query': sparql}).encode()
    req = urllib.request.Request(ENDPOINT, data=data, headers={
        'User-Agent': USER_AGENT, 'Accept': 'application/sparql-results+json'})
    context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as res:
            rows = json.load(res)['results']['bindings']
    except (http.client.HTTPException, ConnectionError) as e:
        # 응답이 중간에 끊긴 경우도 다른 조회 실패처럼 다시 시도할 수 있게 한다
        raise urllib.error.URLError(e) from e
    return [{k: v['value'] for k, v in row.items()} for row in rows]


def qid(uri):
    value = uri.rsplit('/', 1)[-1]
    return value if re.fullmatch(r'Q\d+', value) else ''


def _labels(var):
    return (f'OPTIONAL {{ {var} rdfs:label {var}_ko FILTER(lang({var}_ko)="ko") }} '
            f'OPTIONAL {{ {var} rdfs:label {var}_en FILTER(lang({var}_en)="en") }} ')


def leagues(sport):
    return query(
        'SELECT ?l ?l_ko ?l_en ?sl ?c_ko ?c_en WHERE { '
        f'?l wdt:P641 wd:{SPORT_QIDS[sport]} ; wdt:P31/wdt:P279* wd:Q623109 ; wikibase:sitelinks ?sl . '
        'FILTER NOT EXISTS { ?l wdt:P576 [] } '
        f'{_labels("?l")} OPTIONAL {{ ?l wdt:P17 ?c . {_labels("?c")} }} }}')


def clubs(league_qids):
    """주어진 리그들(한 번에 100개 이하 권장)에 속한 현존 구단."""
    values = ' '.join(f'wd:{q}' for q in league_qids if re.fullmatch(r'Q\d+', q))
    return query(
        'SELECT ?c ?c_ko ?c_en ?sl ?l WHERE { '
        f'VALUES ?l {{ {values} }} ?c wdt:P118 ?l ; wikibase:sitelinks ?sl . '
        'FILTER NOT EXISTS { ?c wdt:P576 [] } '
        # 경기·시즌·인물 항목이 섞이지 않도록 스포츠 팀/클럽 유형만
        'FILTER EXISTS { VALUES ?root { wd:Q12973014 wd:Q847017 } ?c wdt:P31/wdt:P279* ?root } '
        f'{_labels("?c")} }}', timeout=90)


def players(club_qid):
    """해당 구단에 현재 소속(종료일 없음)인 생존 선수."""
    if not re.fullmatch(r'Q\d+', club_qid):
        raise ValueError('invalid qid')
    return query(
        'SELECT ?p ?p_ko ?p_en ?sl WHERE { '
        f'?p p:P54 ?st . ?st ps:P54 wd:{club_qid} . '
        '?p wdt:P31 wd:Q5 ; wikibase:sitelinks ?sl . '
        'FILTER NOT EXISTS { ?st pq:P582 [] } FILTER NOT EXISTS { ?p wdt:P570 [] } '
        'FILTER NOT EXISTS { ?st wikibase:rank wikibase:DeprecatedRank } '
        f'{_labels("?p")} }} ORDER BY DESC(?sl) LIMIT 150', timeout=45)
