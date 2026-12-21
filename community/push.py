"""FCM 푸시 발송. FIREBASE_CREDENTIALS 가 없으면 아무 것도 하지 않는다."""
import logging
import threading

from django.conf import settings

log = logging.getLogger(__name__)
_ready = None
_lock = threading.Lock()
BATCH = 500  # send_each_for_multicast 한 번에 보낼 수 있는 최대 토큰 수


def _init():
    global _ready
    with _lock:
        if _ready is None:
            path = settings.FIREBASE_CREDENTIALS
            if not path:
                _ready = False
            else:
                try:
                    import firebase_admin
                    from firebase_admin import credentials
                    if not firebase_admin._apps:
                        firebase_admin.initialize_app(credentials.Certificate(path))
                    _ready = True
                except Exception:
                    log.exception('Firebase 초기화 실패')
                    _ready = False
        return _ready


def send_push(user, title, body):
    """유저의 모든 기기에 발송하고, 만료된 토큰은 삭제한다. 알림 저장은 이미 끝났으므로 실패해도 예외를 내지 않는다."""
    try:
        from .models import DeviceToken
        tokens = list(DeviceToken.objects.filter(user=user).values_list('token', flat=True))
        if not tokens or not _init():
            return 0
        from firebase_admin import messaging
        sent, dead = 0, []
        for i in range(0, len(tokens), BATCH):
            chunk = tokens[i:i + BATCH]
            try:
                res = messaging.send_each_for_multicast(messaging.MulticastMessage(
                    tokens=chunk, notification=messaging.Notification(title=title, body=body),
                    data={'type': 'notification'}))
            except Exception:
                log.exception('푸시 발송 실패')
                continue
            sent += res.success_count
            dead += [t for t, r in zip(chunk, res.responses) if not r.success and isinstance(
                r.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError))]
        if dead:
            DeviceToken.objects.filter(token__in=dead).delete()
        return sent
    except Exception:
        log.exception('푸시 처리 실패')
        return 0
