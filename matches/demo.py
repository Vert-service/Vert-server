from datetime import timedelta

from django.utils import timezone

from .dates import KST
from .models import Match


def set_demo_dates(league=None):
    """남은 데모 경기를 라운드별로 내일부터 하루씩 배치."""
    today = timezone.now().astimezone(KST).replace(hour=20, minute=0, second=0, microsecond=0)
    qs = Match.objects.filter(league__synced_at__isnull=True, played=False, status='scheduled')
    matches = list(qs.filter(league=league) if league else qs)
    for m in matches:
        m.kickoff = today + timedelta(days=m.round)
    Match.objects.bulk_update(matches, ['kickoff'])
    return len(matches)
