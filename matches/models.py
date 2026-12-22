from django.db import models


class League(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=60)
    season = models.CharField(max_length=9)
    champion_spots = models.PositiveSmallIntegerField(default=1)
    top_spots = models.PositiveSmallIntegerField(default=4)  # 4강(챔스권)
    relegation_spots = models.PositiveSmallIntegerField(default=3)
    synced_at = models.DateTimeField(null=True, blank=True)  # 실데이터를 받은 시각 (없으면 데모)

    def __str__(self):
        return f'{self.name} {self.season}'


class Team(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='teams')
    name = models.CharField(max_length=60)
    short_name = models.CharField(max_length=5)
    attack = models.FloatField(default=1.0)   # 공격력 계수
    defense = models.FloatField(default=1.0)  # 수비 약점 계수(낮을수록 강함)
    points = models.IntegerField(default=0)
    goal_diff = models.IntegerField(default=0)
    goals_for = models.IntegerField(default=0)
    played = models.PositiveSmallIntegerField(default=0)
    position = models.PositiveSmallIntegerField(null=True, blank=True)  # 공식 순위
    external_id = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        unique_together = ('league', 'short_name')

    def __str__(self):
        return self.name


class Match(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='matches')
    round = models.PositiveSmallIntegerField()
    home = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='home_matches')
    away = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='away_matches')
    home_goals = models.PositiveSmallIntegerField(null=True, blank=True)
    away_goals = models.PositiveSmallIntegerField(null=True, blank=True)
    played = models.BooleanField(default=False)
    status = models.CharField(max_length=10, default='scheduled')  # scheduled/live/finished
    minute = models.PositiveSmallIntegerField(default=0)
    home_mult = models.FloatField(default=1.0)  # 잔여 시간 득점률 보정 (퇴장/부상 반영)
    away_mult = models.FloatField(default=1.0)
    kickoff = models.DateTimeField(null=True, blank=True)
    external_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    briefed_at = models.DateTimeField(null=True, blank=True)  # 킥오프 전 브리핑을 보낸 시각 (중복 발송 방지)

    class Meta:
        ordering = ['round', 'id']


class TeamModifier(models.Model):
    """Scenario Lab: 부상/이적 등 가상 패치 (팀 전력 보정)."""
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='modifiers')
    key = models.CharField(max_length=40)
    label = models.CharField(max_length=100)
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    attack_mult = models.FloatField(default=1.0)
    defense_mult = models.FloatField(default=1.0)

    class Meta:
        unique_together = ('league', 'key')


class MatchEvent(models.Model):
    KINDS = ['kickoff', 'goal', 'red', 'injury', 'fulltime']
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name='events')
    minute = models.PositiveSmallIntegerField(default=0)
    kind = models.CharField(max_length=10)
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL)
    text = models.CharField(max_length=200, blank=True)
    briefing = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']


class ProbSnapshot(models.Model):
    """이벤트 직후의 전 팀 확률 (라이브 그래프용)."""
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='snapshots')
    event = models.OneToOneField(MatchEvent, null=True, blank=True, on_delete=models.CASCADE)
    minute = models.PositiveSmallIntegerField(default=0)
    data = models.JSONField()  # {team_id: {title, top, relegation}}
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']


class TimelinePoint(models.Model):
    """라운드가 끝난 시점의 전 팀 확률 (시즌 타임라인)."""
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='timeline')
    season = models.CharField(max_length=9)
    round = models.PositiveSmallIntegerField()
    data = models.JSONField()  # {team_id: {title, top, relegation}}
    estimated = models.BooleanField(default=False)  # 나중에 되돌려 계산한 값 (당시 예측이 아님)
    ai_text = models.JSONField(default=dict, blank=True)  # {team_id: AI 가 다듬은 해설}
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['round']
        unique_together = ('league', 'season', 'round')

