from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

KST = ZoneInfo('Asia/Seoul')
PREDICT_DAYS = 2  # 모레 경기까지 예측 가능


def predict_window():
    """(지금, 모레 자정 직전) — 이 사이에 시작하는 경기만 예측할 수 있다."""
    now = timezone.now()
    last = now.astimezone(KST).date() + timedelta(days=PREDICT_DAYS)
    return now, datetime.combine(last, time.max, tzinfo=KST)
