"""FCM 푸시 발송. FIREBASE_CREDENTIALS 가 없으면 아무 것도 하지 않는다."""
import logging

from django.conf import settings

log = logging.getLogger(__name__)
_ready = None


def _init():
    global _ready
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
    """유저의 모든 기기에 발송하고, 만료된 토큰은 삭제한다."""
    from .models import DeviceToken
    tokens = list(DeviceToken.objects.filter(user=user).values_list('token', flat=True))
    if not tokens or not _init():
        return 0
    from firebase_admin import messaging
    msg = messaging.MulticastMessage(
        tokens=tokens, notification=messaging.Notification(title=title, body=body),
        data={'type': 'notification'})
    try:
        res = messaging.send_each_for_multicast(msg)
    except Exception:
        log.exception('푸시 발송 실패')
        return 0
    dead = [t for t, r in zip(tokens, res.responses)
            if not r.success and isinstance(r.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError))]
    if dead:
        DeviceToken.objects.filter(token__in=dead).delete()
    return res.success_count
