import hashlib
import re
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, AuthenticationFailed, Throttled, ValidationError

from matches.models import Team

from . import sms
from .models import AuthToken, EmailVerification

CODE_TTL = timedelta(minutes=10)
RESEND_AFTER = timedelta(seconds=60)
MAX_PER_HOUR = 5
MAX_ATTEMPTS = 5


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _issue_code(key):
    """key(이메일 또는 전화번호)의 새 인증번호를 만들어 저장하고 반환."""
    now = timezone.now()
    row = EmailVerification.objects.filter(email=key).first()
    if row and now - row.sent_at < RESEND_AFTER:
        raise Throttled(detail='인증번호는 1분 뒤에 다시 요청할 수 있습니다')
    in_window = row is not None and now - row.window_start < timedelta(hours=1)
    if in_window and row.sent_count >= MAX_PER_HOUR:
        raise Throttled(detail='요청이 너무 많습니다. 1시간 뒤에 다시 시도해 주세요')
    code = f'{secrets.randbelow(10 ** 6):06d}'
    EmailVerification.objects.update_or_create(email=key, defaults={
        'code_hash': make_password(code), 'expires': now + CODE_TTL, 'attempts': 0, 'sent_at': now,
        'window_start': row.window_start if in_window else now,
        'sent_count': row.sent_count + 1 if in_window else 1, 'token_digest': ''})
    return code


def send_code(email):
    code = _issue_code(email)
    send_mail('[Vert] 이메일 인증번호', f'인증번호는 {code} 입니다. 10분 안에 입력해 주세요.',
              settings.DEFAULT_FROM_EMAIL, [email])


def verify_code(email, code):
    """성공 시 회원가입에 사용할 1회용 토큰을 반환."""
    row = EmailVerification.objects.filter(email=email).first()
    if not row or row.expires < timezone.now() or row.attempts >= MAX_ATTEMPTS:
        raise ValidationError({'code': '인증번호가 만료되었습니다. 다시 요청해 주세요'})
    row.attempts += 1
    row.save(update_fields=['attempts'])
    if not check_password(code, row.code_hash):
        raise ValidationError({'code': '인증번호가 일치하지 않습니다'})
    token = secrets.token_urlsafe(32)
    row.token_digest = digest(token)
    row.save(update_fields=['token_digest'])
    return token


def phone_key(account, phone):
    """문자 인증은 계정에 묶는다. EmailVerification 테이블의 email 칸을 키로 함께 쓴다."""
    return f'sms:{account.pk}:{phone}'


def send_phone_code(account, phone):
    use_sms = sms.configured()
    if not use_sms and not settings.DEBUG:
        raise APIException('문자 발송 서비스가 설정되지 않았습니다')
    if use_sms and not re.fullmatch(r'01\d{8,9}', phone):
        raise ValidationError({'phone': '국내 휴대전화 번호만 인증할 수 있습니다'})
    # 번호를 바꿔 가며 계속 요청하지 못하도록 계정 단위로도 제한
    count_key = f'sms-count:{account.pk}'
    count = cache.get(count_key, 0)
    if count >= MAX_PER_HOUR:
        raise Throttled(detail='요청이 너무 많습니다. 1시간 뒤에 다시 시도해 주세요')
    key = phone_key(account, phone)
    code = _issue_code(key)
    cache.set(count_key, count + 1, 3600)  # 발송에 실패해도 횟수에 포함
    if not use_sms:
        print(f'[Vert SMS] {phone} 인증번호 {code}', flush=True)  # 개발용
        return
    try:
        sms.send(phone, f'[Vert] 인증번호는 {code} 입니다. 10분 안에 입력해 주세요.')
    except sms.SmsError:
        EmailVerification.objects.filter(email=key).delete()  # 바로 다시 요청할 수 있게
        raise APIException('문자를 보내지 못했습니다. 잠시 후 다시 시도해 주세요')


def consume_token(key, token):
    """verify_code 가 발급한 토큰이 맞으면 사용 처리."""
    if not token:
        return False
    # 조회 없이 조건부 삭제 한 번으로 처리해, 동시에 들어온 요청 중 하나만 성공한다
    deleted, _ = EmailVerification.objects.filter(
        email=key, token_digest=digest(str(token)), expires__gte=timezone.now()).delete()
    return deleted == 1


def issue_token(account):
    token = secrets.token_urlsafe(32)
    AuthToken.objects.create(account=account, digest=digest(token))
    return token


def account_from_request(request, required=False):
    header = request.headers.get('Authorization', '')
    if header.startswith('Token '):
        row = AuthToken.objects.select_related('account__app_user').filter(digest=digest(header[6:])).first()
        if not row:
            raise AuthenticationFailed('로그인이 만료되었습니다')
        return row.account
    if required:
        raise AuthenticationFailed('로그인이 필요합니다')
    return None


def claim_app_user(device_id):
    """이 기기의 익명 기록(예측·알림)을 계정으로 이전. 로그아웃 후에는 새 익명 유저가 생긴다."""
    from community.models import AppUser
    user = AppUser.objects.filter(device_id=device_id).first() if device_id else None
    if user is None or hasattr(user, 'account'):
        user = AppUser(nickname='')
    user.device_id = f'acct-{uuid.uuid4().hex}'
    user.save()
    return user


# 구단(Wikidata) → 시뮬레이션 팀 매칭용 별칭
ALIASES = {
    'Man City': ['manchester city'], 'Man United': ['manchester united'], 'Nottm Forest': ['nottingham forest'],
    'Wolves': ['wolverhampton'], 'Brighton': ['brighton'], 'Atletico': ['atletico madrid', 'atlético madrid'],
    'Athletic': ['athletic bilbao', 'athletic club'], 'Betis': ['real betis'], 'Bayern': ['bayern'],
    'Leverkusen': ['leverkusen'], 'Gladbach': ['mönchengladbach'], 'Inter': ['inter milan', 'internazionale'],
    'Milan': ['ac milan'], 'Verona': ['verona'], 'Werder': ['werder'], 'Mainz': ['mainz'],
}


def _normalize(value):
    value = re.sub(r'\b(a\.?f\.?c\.?|f\.?c\.?|c\.?f\.?)(?=\s|$)', ' ', value.lower())
    return ' '.join(value.split())


def sim_team_for(club):
    """선호 구단이 시뮬레이션 리그에 있으면 해당 matches.Team, 없으면 None."""
    if club is None:
        return None
    codes = [c for c in club.leagues.values_list('sim_code', flat=True) if c]
    names = [_normalize(club.name_en), _normalize(club.name)]
    for team in Team.objects.filter(league__code__in=codes):
        for key in ALIASES.get(team.name, [_normalize(team.name)]):
            if any(re.search(rf'(?<!\w){re.escape(key)}(?!\w)', n) for n in names):
                return team
    return None


@transaction.atomic
def apply_preferences(account):
    """선호 구단을 기존 응원팀(app_user.favorite_team)에도 반영."""
    user = account.app_user
    team = sim_team_for(account.favorite_club)
    if (team.id if team else None) != user.favorite_team_id:
        user.favorite_team, user.title_alert_on = team, False
        user.save(update_fields=['favorite_team', 'title_alert_on'])
