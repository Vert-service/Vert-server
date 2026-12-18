from django.db import models

from catalog.models import CatalogLeague, Club, Player


class Account(models.Model):
    email = models.EmailField(unique=True)
    name = models.CharField(max_length=50)
    phone = models.CharField(max_length=20)
    password = models.CharField(max_length=128)  # Django 해시
    app_user = models.OneToOneField('community.AppUser', on_delete=models.CASCADE, related_name='account')
    favorite_league = models.ForeignKey(CatalogLeague, null=True, blank=True, on_delete=models.SET_NULL)
    favorite_club = models.ForeignKey(Club, null=True, blank=True, on_delete=models.SET_NULL)
    favorite_player = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL)
    sports = models.JSONField(default=list, blank=True)  # 관심 종목 코드
    photo = models.ImageField(upload_to='profiles/', null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    @property
    def is_authenticated(self):
        return True


class AuthToken(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name='tokens')
    digest = models.CharField(max_length=64, unique=True)  # 원문은 저장하지 않음
    created = models.DateTimeField(auto_now_add=True)


class EmailVerification(models.Model):
    email = models.EmailField(unique=True)
    code_hash = models.CharField(max_length=128)
    expires = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField()
    window_start = models.DateTimeField()
    sent_count = models.PositiveSmallIntegerField(default=0)
    token_digest = models.CharField(max_length=64, blank=True)
