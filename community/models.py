from django.db import models

from matches.models import League, Team


class AppUser(models.Model):
    """로그인 없는 기기 기반 익명 유저."""
    device_id = models.CharField(max_length=64, unique=True)
    nickname = models.CharField(max_length=30)
    favorite_team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL)
    points = models.IntegerField(default=1000)  # 가상 포인트 (현금 가치 없음)
    created = models.DateTimeField(auto_now_add=True)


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
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'league', 'team', 'kind')
