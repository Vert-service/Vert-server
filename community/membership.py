"""멤버쉽 단계와 제한. 제한은 여기 값 하나로 서버에서 강제한다."""
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

FREE, PLUS, PRO = 'free', 'plus', 'pro'
RANK = {FREE: 0, PLUS: 1, PRO: 2}
NAMES = {FREE: '무료', PLUS: '플러스', PRO: '프로'}
# None 은 무제한
LIMITS = {
    FREE: {'match_picks_per_day': 3, 'champion_picks': 1, 'sim_results': 3, 'sim_scenarios': 1, 'upset_alerts': 0, 'point_rate': 1.0,
             'path_runs_per_day': 3, 'saved_paths': 1, 'prob_alerts': 1, 'timeline_rounds': 5,
            'kickoff_briefing': False},
    PLUS: {'match_picks_per_day': 10, 'champion_picks': 5, 'sim_results': 15, 'sim_scenarios': None, 'upset_alerts': 3, 'point_rate': 1.5,
            'path_runs_per_day': None, 'saved_paths': 5, 'prob_alerts': 5, 'timeline_rounds': None,
            'kickoff_briefing': True},
    PRO: {'match_picks_per_day': None, 'champion_picks': None, 'sim_results': None, 'sim_scenarios': None, 'upset_alerts': 10, 'point_rate': 2.0,
            'path_runs_per_day': None, 'saved_paths': None, 'prob_alerts': 20, 'timeline_rounds': None,
            'kickoff_briefing': True},
}


def plan_of(user):
    """기간이 지난 이용권은 무료로 본다."""
    if user is None or user.plan not in RANK:
        return FREE
    if user.plan_expires and user.plan_expires <= timezone.now():
        return FREE
    return user.plan


CREATOR_FEATURES = [
    '공유 카드의 Vert 문구 대신 내 채널명 표시',
    '내 사이트·블로그에 붙이는 확률 위젯',
    'API 키 (최대 5만 회 시뮬레이션)',
]


def creator_active(user):
    """크리에이터 애드온은 멤버쉽 단계와 무관하다."""
    return bool(user and user.creator and (not user.creator_expires or user.creator_expires > timezone.now()))


def limit(user, key):
    return LIMITS[plan_of(user)][key]


def require(user, key, count, label):
    """count 는 이번 요청까지 포함한 사용량."""
    allowed = limit(user, key)
    if allowed is not None and count > allowed:
        name = NAMES[plan_of(user)]
        raise PermissionDenied(f'{name} 멤버쉽은 {label} {allowed}개까지예요. 멤버쉽에서 확인해 주세요')


def features(plan):
    v = LIMITS[plan]
    many = lambda n: '무제한' if n is None else f'{n}개'
    rows = [
        f"경기 예측 하루 {many(v['match_picks_per_day'])}",
        f"우승팀 예측 동시에 {many(v['champion_picks'])}",
        f"시뮬레이터 결과 지정 {many(v['sim_results'])}",
        f"시나리오 {many(v['sim_scenarios'])}",
        '경로 계산기 하루 ' + ('무제한' if v['path_runs_per_day'] is None else f"{v['path_runs_per_day']}회"),
        f"경로 저장·비교 {many(v['saved_paths'])}",
        f"확률 조건 알림 {many(v['prob_alerts'])}",
        '확률 타임라인 ' + ('시즌 전체' if v['timeline_rounds'] is None else f"최근 {v['timeline_rounds']}라운드"),
        '내 팀 킥오프 전 브리핑' + ('' if v['kickoff_briefing'] else ' 없음'),
        f"이변 경기 알림 {v['upset_alerts']}개" if v['upset_alerts'] else '이변 경기 알림 없음',
        f"포인트 적립 {v['point_rate']:g}배",
    ]
    if plan == PRO:
        rows.append('Pro API·임베드 위젯 (최대 5만 회 시뮬레이션)')
    return rows
