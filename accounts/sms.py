"""솔라피(Solapi) 문자 발송. 서명·요청 형식은 공식 SDK(solapi-nodejs) 기준."""
import hashlib
import hmac
import http.client
import json
import logging
import secrets
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone

import certifi
from django.conf import settings

ENDPOINT = 'https://api.solapi.com/messages/v4/send-many/fast'
log = logging.getLogger(__name__)


class SmsError(Exception):
    pass


def configured():
    return all((settings.SOLAPI_API_KEY, settings.SOLAPI_API_SECRET, settings.SOLAPI_SENDER))


def _authorization():
    date = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    salt = secrets.token_hex(16)
    signature = hmac.new(settings.SOLAPI_API_SECRET.encode(), (date + salt).encode(), hashlib.sha256).hexdigest()
    return f'HMAC-SHA256 apiKey={settings.SOLAPI_API_KEY}, date={date}, salt={salt}, signature={signature}'


def send(to, text):
    body = {'messages': [{'to': to, 'from': settings.SOLAPI_SENDER, 'text': text}]}
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(), headers={
        'Authorization': _authorization(), 'Content-Type': 'application/json'})
    context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(req, timeout=10, context=context) as res:
            failed = json.load(res).get('failedMessageList')
    except urllib.error.HTTPError as e:
        # 응답 본문에는 원인(errorCode)만 있고 인증번호는 없다
        log.error('solapi HTTP %s: %s', e.code, e.read(300).decode(errors='replace'))
        raise SmsError from e
    except (OSError, http.client.HTTPException, ValueError) as e:
        log.error('solapi request failed: %s', type(e).__name__)
        raise SmsError from e
    if failed:
        log.error('solapi rejected: %s', [f.get('statusCode') for f in failed])
        raise SmsError
