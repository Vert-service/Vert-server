from django.db import models
from django.utils import timezone

from matches.models import League, Team


class AppUser(models.Model):
    """로그인 없는 기기 기반 익명 유저."""
    device_id = models.CharField(max_length=64, unique=True)
    nickname = models.CharField(max_length=30)
    favorite_team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL)
    points = models.IntegerField(default=1000)  # 가상 포인트 (현금 가치 없음)
    plan = models.CharField(max_length=10, default='free')  # free / plus / pro
    plan_expires = models.DateTimeField(null=True, blank=True)  # 비어 있으면 기간 제한 없음
    streak = models.PositiveIntegerField(default=0)
    last_checkin = models.DateField(null=True, blank=True)
    badge = models.CharField(max_length=20, blank=True)
    badges = models.JSONField(default=list, blank=True)
    api_key = models.CharField(max_length=40, blank=True, db_index=True)
    # 크리에이터 이용권: 멤버쉽 단계와 별개인 애드온
    creator = models.BooleanField(default=False)
    creator_expires = models.DateTimeField(null=True, blank=True)  # 비어 있으면 기간 제한 없음
    channel_name = models.CharField(max_length=20, blank=True)     # 공유 카드·위젯에 표시
    widget_key = models.CharField(max_length=40, blank=True, db_index=True)  # 공개 위젯 주소용 (읽기 전용)
    # 스토어 구독: 관리자·포인트 지급분과 따로 저장해, 구독이 끝나도 지급받은 이용권은 남는다
    store_id = models.CharField(max_length=40, blank=True, db_index=True)  # RevenueCat 유저 식별자
    store_plan = models.CharField(max_length=10, default='free')
    store_plan_expires = models.DateTimeField(null=True, blank=True)  # 비어 있으면 기간 제한 없음
    store_creator = models.BooleanField(default=False)
    store_creator_expires = models.DateTimeField(null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    # 기본 알림 설정
    alert_predictions = models.BooleanField(default=True)  # 내가 예측한 경기 결과
    alert_favorite = models.BooleanField(default=True)     # 선호 구단 경기 결과
    alert_title = models.BooleanField(default=True)        # 선호 구단 우승 확률 돌파
    alert_threshold = models.PositiveSmallIntegerField(default=50)  # 5% 단위
    title_alert_on = models.BooleanField(default=False)    # 이미 돌파 알림을 보낸 상태


class Prediction(models.Model):
    KINDS = ('champion', 'darkhorse')  # darkhorse: 4강(상위권) 진입
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name='predictions')
    league = models.ForeignKey(League, on_delete=models.CASCADE)
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    kind = models.CharField(max_length=10)
    confidence = models.PositiveSmallIntegerField()  # 유저가 믿는 확률(%)
    stake = models.PositiveIntegerField()
    ai_prob = models.FloatField()  # 예측 시점의 AI 확률
    settled = models.BooleanField(default=False)
    correct = models.BooleanField(null=True)
    payout = models.IntegerField(default=0)
    created = models.DateTimeField(default=timezone.now, editable=False)
    updated = models.DateTimeField(default=timezone.now, editable=False)  # 마지막으로 예측 값을 바꾼 시각 (인증 카드)

    class Meta:
        unique_together = ('user', 'league', 'team', 'kind')

    EDIT_FIELDS = {'confidence', 'stake', 'ai_prob'}

    def save(self, *args, **kwargs):
        """만들 때는 created 와 updated 를 같은 시각으로, 예측 값을 바꿀 때만 updated 를 올린다 (정산 저장은 제외)."""
        fields = kwargs.get('update_fields')
        if self._state.adding:
            self.created = self.updated = timezone.now()
        elif fields is None or self.EDIT_FIELDS & set(fields):
            self.updated = timezone.now()
            if fields is not None:
                kwargs['update_fields'] = {*fields, 'updated'}
        super().save(*args, **kwargs)


class AlertRule(models.Model):
    KINDS = ('title_over', 'upset_kickoff')
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name='rules')
    kind = models.CharField(max_length=20)
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE)
    league = models.ForeignKey(League, on_delete=models.CASCADE)
    threshold = models.FloatField()
    last_fired_key = models.CharField(max_length=60, blank=True)  # 중복 발송 방지


class Notification(models.Model):
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=100)
    body = models.CharField(max_length=300)
    read = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class DeviceToken(models.Model):
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE)
    token = models.CharField(max_length=255, unique=True)
    platform = models.CharField(max_length=10, default='')


class MatchPrediction(models.Model):
    """경기 승/무/패 예측 (포인트 없음)."""
    PICKS = ('H', 'D', 'A')
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name='match_predictions')
    match = models.ForeignKey('matches.Match', on_delete=models.CASCADE, related_name='predictions')
    pick = models.CharField(max_length=1)
    correct = models.BooleanField(null=True)
    created = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = ('user', 'match')


class PointLog(models.Model):
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name='point_logs')
    amount = models.IntegerField()
    reason = models.CharField(max_length=60)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class RankingSnapshot(models.Model):
    day = models.DateField(unique=True)  # 낮 12시 기준 날짜
    rows = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)


class PathRun(models.Model):
    """경로 계산기 실행 기록. 하루 사용 횟수를 세는 데 쓴다."""
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name='path_runs')
    league = models.ForeignKey(League, on_delete=models.CASCADE)
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)


class SavedPath(models.Model):
    """저장한 경로 계산 결과 (비교용)."""
    user = models.ForeignKey(AppUser, on_delete=models.CASCADE, related_name='saved_paths')
    league = models.ForeignKey(League, on_delete=models.CASCADE)
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    goal = models.CharField(max_length=10)  # title / top / survive
    target = models.PositiveSmallIntegerField()
    games = models.PositiveSmallIntegerField()
    result = models.JSONField()  # {base, min_wins, rows: [{wins, prob}]}
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']

