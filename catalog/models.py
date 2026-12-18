from django.db import models

SPORTS = [('football', '축구'), ('baseball', '야구'), ('basketball', '농구'), ('volleyball', '배구')]


class CatalogLeague(models.Model):
    """선호 선택용 리그 목록 (출처: Wikidata, CC0). 확률 계산용 matches.League 와는 별개."""
    qid = models.CharField(max_length=20, unique=True)
    sport = models.CharField(max_length=12, choices=SPORTS, db_index=True)
    name = models.CharField(max_length=200)
    name_en = models.CharField(max_length=200, blank=True)
    country = models.CharField(max_length=100, blank=True)
    rank = models.PositiveIntegerField(default=0)  # 위키백과 언어판 수 (인지도 정렬용)
    sim_code = models.CharField(max_length=20, blank=True)  # matches.League.code 와 연결


class Club(models.Model):
    qid = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=200)
    name_en = models.CharField(max_length=200, blank=True)
    rank = models.PositiveIntegerField(default=0)
    leagues = models.ManyToManyField(CatalogLeague, related_name='clubs')
    players_fetched = models.BooleanField(default=False)


class Player(models.Model):
    qid = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    name_en = models.CharField(max_length=200, blank=True)
    rank = models.PositiveIntegerField(default=0)
    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name='players')

    class Meta:
        unique_together = ('qid', 'club')
