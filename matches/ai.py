"""AI 브리핑 문장 다듬기 (Google Gemini API).

확률 계산은 시뮬레이션이 맡고, 여기서는 규칙으로 만든 초안을 자연스러운 문장으로
다시 쓰기만 한다. 키가 없거나 호출·검증에 실패하면 None → 호출 쪽이 초안을 그대로 쓴다.
"""
import json
import logging
import re
from collections import Counter
import ssl
import urllib.request

import certifi
from django.conf import settings

log = logging.getLogger(__name__)

URL = 'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
SYSTEM = (
    '너는 축구 우승·강등 확률 앱의 브리핑 작성자다. 사용자가 준 초안의 사실만 사용해 '
    '한국어 2~3문장으로 자연스럽게 다시 써라. 초안에 없는 선수·팀·수치·원인은 절대 추가하지 말고, '
    '초안의 숫자는 그대로 유지하라. 이모지·마크다운·따옴표 없이 본문만 출력하라.'
)
MAX_LEN = 400
_CTX = ssl.create_default_context(cafile=certifi.where())  # 맥 파이썬의 인증서 누락 대비


def _numbers(text):
    return Counter(re.findall(r'\d+(?:\.\d+)?', text))


def rewrite(draft):
    """초안을 AI로 다듬은 문장. 사용 불가·실패·검증 불통과면 None."""
    key = settings.AI_API_KEY
    if not key or not draft:
        return None
    body = json.dumps({
        'systemInstruction': {'parts': [{'text': SYSTEM}]},
        'contents': [{'role': 'user', 'parts': [{'text': draft}]}],
        'generationConfig': {'maxOutputTokens': 300, 'temperature': 0.4},
    }).encode()
    req = urllib.request.Request(URL.format(model=settings.AI_MODEL), data=body, headers={
        'x-goog-api-key': key,
        'content-type': 'application/json',
    })
    try:
        with urllib.request.urlopen(req, timeout=settings.AI_TIMEOUT, context=_CTX) as res:
            text = json.load(res)['candidates'][0]['content']['parts'][0]['text'].strip()
    except Exception as e:  # 네트워크·한도·형식 오류 모두 초안으로 대체
        log.warning('AI 브리핑 실패: %s', type(e).__name__)
        return None
    # 숫자 토큰이 초안과 정확히 같고(누락·변경·추가 없음) 길이가 적당할 때만 채택
    if not text or len(text) > MAX_LEN or _numbers(text) != _numbers(draft):
        return None
    return text
