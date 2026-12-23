"""공급사에서 받은 순위·일정을 DB 에 반영한다."""
import unicodedata

from django.db import transaction
from django.utils import timezone

from .models import Match, Team, TeamModifier
from .names import TEAM_KO

# 공급사의 정식 명칭에서 우리 팀 이름을 찾는 열쇳말 (없으면 팀 이름 자체)
KEYS = {
    'Man City': ['manchester city'], 'Man United': ['manchester united'], 'Nottm Forest': ['nottingham'],
    'Wolves': ['wolverhampton'], 'Atletico': ['atletico'], 'Athletic': ['athletic club'], 'Betis': ['real betis'],
    'Inter': ['internazionale'], 'Milan': ['ac milan'], 'Rayo': ['rayo vallecano'], 'Celta': ['celta'],
    'Gladbach': ['monchengladbach'], 'Bayern': ['bayern'], 'Alaves': ['alaves'], 'Santander': ['racing'],
    'La Coruna': ['coruna'], 'Malaga': ['malaga'], 'Hamburg': ['hamburger'], 'Koln': ['koln'], 'Hull': ['hull city'],
}


def _plain(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value.lower()) if not unicodedata.combining(c))


def canonical_name(full_name, short_name):
    """아는 팀이면 기존 영문 이름(한글 이름표의 키), 아니면 공급사의 짧은 이름."""
    text = _plain(full_name)
    if 'espanyol' in text:  # 'RCD Espanyol de Barcelona'
        return 'Espanyol'
    found = [(len(key), name) for name in TEAM_KO for key in KEYS.get(name, [_plain(name)]) if key in text]
    return max(found)[1] if found else short_name[:60]


def _playing_minute(kickoff):
    """분 단위 정보가 없어 킥오프부터 지난 시간으로 추정. 하프타임 15분은 빼고 그동안은 45분."""
    elapsed = int((timezone.now() - kickoff).total_seconds() // 60)
    return max(0, elapsed) if elapsed <= 45 else max(45, min(90, elapsed - 15))


def _strength(teams):
    """경기당 득점·실점을 리그 평균과 비교. 시즌 초반에는 평균 쪽으로 당긴다."""
    games = sum(t['played'] for t in teams) or 1
    average = sum(t['goals_for'] for t in teams) / games or 1.35
    weight = 5  # 가상의 평균 경기 수
    return {t['id']: (
        (t['goals_for'] + average * weight) / ((t['played'] + weight) * average),
        (t['goals_against'] + average * weight) / ((t['played'] + weight) * average),
    ) for t in teams}


SYNCED_MATCH_FIELDS = ['round', 'kickoff', 'status', 'home', 'away', 'home_goals', 'away_goals', 'played', 'minute']


@transaction.atomic
def apply(league, data):
    """반환: 이번에 새로 끝난 경기 목록."""
    strength = _strength(data['teams'])
    existing = list(Team.objects.filter(league=league))
    by_external = {t.external_id: t for t in existing if t.external_id}
    by_name = {t.name: t for t in existing}
    used_short = set()
    # 옛 약칭이 새 약칭과 겹치지 않도록 잠시 비워 둔다 (남는 팀은 아래에서 저장, 빠진 팀은 삭제)
    for i, team in enumerate(existing):
        Team.objects.filter(pk=team.pk).update(short_name=f'~{i}')
    teams = {}
    for row in data['teams']:
        name = canonical_name(row['name'], row['short_name'])
        team = by_external.get(row['id']) or by_name.get(name) or Team(league=league)
        short = (team.short_name if team.pk else (row['tla'] or name[:3]).upper())[:5]
        for n in range(2, 100):
            taken = short in used_short or Team.objects.filter(league=league, short_name=short).exclude(pk=team.pk).exists()
            if not taken:
                break
            short = f'{short[:3]}{n}'
        used_short.add(short)
        team.external_id, team.name, team.short_name = row['id'], name, short
        team.attack, team.defense = strength[row['id']]
        for field in ('position', 'played', 'points', 'goals_for', 'goal_diff'):
            setattr(team, field, row[field])
        team.save()
        teams[row['id']] = team

    # 데모 데이터와 이번 시즌에 없는 팀은 정리한다 (가상의 부상 시나리오 포함)
    Match.objects.filter(league=league, external_id__isnull=True).delete()
    TeamModifier.objects.filter(league=league).delete()
    Team.objects.filter(league=league).exclude(pk__in=[t.pk for t in teams.values()]).delete()

    matches = {m.external_id: m for m in Match.objects.filter(league=league)}
    first_sync = league.synced_at is None
    finished = []
    for row in data['matches']:
        if row['home'] not in teams or row['away'] not in teams:
            continue
        if row['status'] == 'cancelled' and row['id'] not in matches:
            continue  # 처음부터 취소된 경기는 만들지 않는다
        match = matches.get(row['id']) or Match(league=league, external_id=row['id'])
        newly = row['status'] == 'finished' and match.status != 'finished' and match.pk is not None
        match.round, match.kickoff, match.status = row['round'], row['kickoff'], row['status']
        match.home, match.away = teams[row['home']], teams[row['away']]
        match.home_goals, match.away_goals = row['home_goals'], row['away_goals']
        match.played = row['status'] == 'finished'
        if match.status == 'live':
            match.minute = _playing_minute(match.kickoff)
        else:
            match.minute = 90 if match.played else 0
        # 읽은 뒤 저장된 briefed_at 등을 옛 값으로 덮지 않도록 동기화가 관리하는 필드만 저장한다
        match.save(update_fields=SYNCED_MATCH_FIELDS if match.pk else None)
        if newly and not first_sync:
            finished.append(match)
    league.season, league.synced_at = data['season'], timezone.now()
    league.save(update_fields=['season', 'synced_at'])
    return finished
