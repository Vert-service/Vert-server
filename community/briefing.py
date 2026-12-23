"""킥오프 전 브리핑: 응원팀 경기가 곧 시작할 때 승·무·패 확률과 걸린 것을 알린다."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from matches.models import Match
from matches.names import team_ko
from matches.views import _run

from . import membership
from .models import AppUser, Notification
from .services import win_probs

LEAD = timedelta(minutes=60)
METRICS = (('title', '우승'), ('top', '4강'), ('relegation', '강등'))


def _probs(league, overrides, team_id):
    return next(r for r in _run(league, overrides, [], 3000, seed=7) if r['id'] == team_id)


def stake_line(match, team_id):
    """이기면·지면 확률이 어떻게 되는지 한 줄. 걸린 지표가 없으면 빈 문자열."""
    win, lose = ('H', 'A') if match.home_id == team_id else ('A', 'H')
    now = _probs(match.league, {}, team_id)
    if_win = _probs(match.league, {match.id: win}, team_id)
    if_lose = _probs(match.league, {match.id: lose}, team_id)
    for key, label in METRICS:
        if max(now[key], if_win[key], if_lose[key]) >= 1 and if_win[key] != if_lose[key]:
            return f'{label} 확률 {now[key]}% · 이기면 {if_win[key]}%, 지면 {if_lose[key]}%'
    return ''


def _body(match, team_id):
    ph, pd, pa = win_probs(match)
    mine, other = (ph, pa) if match.home_id == team_id else (pa, ph)
    total = ph + pd + pa
    win, draw = round(mine / total * 100), round(pd / total * 100)
    head = f'승 {win}% · 무 {draw}% · 패 {max(0, 100 - win - draw)}%'
    line = stake_line(match, team_id)
    return f'{head}\n{line}' if line else head


def _due(now):
    return Match.objects.filter(status='scheduled', played=False, briefed_at__isnull=True,
                                kickoff__gt=now, kickoff__lte=now + LEAD)


@transaction.atomic  # 발송 표시와 알림 저장은 함께 반영되거나 함께 취소된다
def brief_match(match, now=None):
    # 표시 시점의 상태·킥오프로 다시 확인한다. 바뀐 경기는 남겨 두고, 겹친 실행은 처음 표시한 쪽만 보낸다
    now = now or timezone.now()
    if not _due(now).filter(pk=match.pk).update(briefed_at=now):
        return 0
    match = Match.objects.select_related('league', 'home', 'away').get(pk=match.pk)  # 잠긴 최신 값
    fans = AppUser.objects.filter(alert_favorite=True, favorite_team_id__in=[match.home_id, match.away_id])
    users = [u for u in fans if membership.limit(u, 'kickoff_briefing')]
    if not users:  # 받을 사람이 생길 수 있으니 발송 표시를 되돌린다
        transaction.set_rollback(True)
        return 0
    bodies, sent = {}, 0
    for user in users:
        team_id = user.favorite_team_id
        if team_id not in bodies:  # 같은 팀 팬에게는 한 번만 계산한다
            bodies[team_id] = _body(match, team_id)
        Notification.objects.create(
            user=user, title=f'곧 킥오프 · {team_ko(match.home.name)} vs {team_ko(match.away.name)}',
            body=bodies[team_id])
        sent += 1
    return sent


def send_due(now=None):
    """지금부터 LEAD 안에 시작하는 경기의 브리핑을 보낸다. 반환: 만든 알림 수."""
    return sum(brief_match(m, now) for m in _due(now or timezone.now()))
