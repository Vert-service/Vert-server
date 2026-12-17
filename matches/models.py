from django.db import models


class League(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=60)
    season = models.CharField(max_length=9)
    champion_spots = models.PositiveSmallIntegerField(default=1)
    top_spots = models.PositiveSmallIntegerField(default=4)  # 4강(챔스권)
    relegation_spots = models.PositiveSmallIntegerField(default=3)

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
