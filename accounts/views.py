import re

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.decorators import api_view, parser_classes
from rest_framework.exceptions import Throttled, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from catalog.models import SPORTS, CatalogLeague, Club, Player

from .models import Account, AuthToken, EmailVerification
from .services import (account_from_request, apply_preferences, claim_app_user, consume_token, digest, issue_token,
                       phone_key, send_code, send_phone_code, verify_code)

MAX_PHOTO = 5 * 1024 * 1024
MAX_LOGIN_FAILS = 10


def _text(data, key, label, max_length):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError({key: f'{label}을(를) 입력해 주세요'})
    if len(value.strip()) > max_length:
        raise ValidationError({key: f'{label}이(가) 너무 깁니다'})
    return value.strip()


def _email(data):
    email = _text(data, 'email', '이메일', 254).lower()
    try:
        validate_email(email)
    except DjangoValidationError:
        raise ValidationError({'email': '이메일 형식이 올바르지 않습니다'})
    return email


def _new_password(data):
    password = _text(data, 'password', '비밀번호', 128)
    try:
        validate_password(password)
    except DjangoValidationError as e:
        raise ValidationError({'password': ' '.join(e.messages)})
    return password


def _phone(data):
    phone = re.sub(r'[\s-]', '', _text(data, 'phone', '전화번호', 20))
    if not re.fullmatch(r'\+?\d{9,15}', phone):
        raise ValidationError({'phone': '전화번호 형식이 올바르지 않습니다'})
    return phone


def _choice(data, key, model):
    value = data.get(key)
    if value in (None, ''):
        return None
    try:
        return model.objects.get(pk=int(value))
    except (model.DoesNotExist, TypeError, ValueError):
        raise ValidationError({key: '존재하지 않는 항목입니다'})


def _preferences(data, account):
    for key, field, model in (('favorite_league_id', 'favorite_league', CatalogLeague),
                              ('favorite_club_id', 'favorite_club', Club),
                              ('favorite_player_id', 'favorite_player', Player)):
        if key in data:
            setattr(account, field, _choice(data, key, model))


SPORT_CODES = [code for code, _ in SPORTS]


def _sports(data, account):
    if 'sports' not in data:
        return
    # multipart 는 같은 키를 여러 번 보낸다
    value = data.getlist('sports') if hasattr(data, 'getlist') else data.get('sports')
    if not isinstance(value, list) or any(v not in SPORT_CODES for v in value):
        raise ValidationError({'sports': '종목 목록이 올바르지 않습니다'})
    account.sports = [c for c in SPORT_CODES if c in value]


def sports_of(account):
    """고른 종목 + 선호 리그의 종목. 아무것도 없으면 축구."""
    chosen = set(account.sports)
    if account.favorite_league:
        chosen.add(account.favorite_league.sport)
    return [c for c in SPORT_CODES if c in chosen] or ['football']


def account_json(request, account):
    def ref(obj, **extra):
        return None if obj is None else {'id': obj.id, 'name': obj.name, **extra}

    league = account.favorite_league
    return {
        'email': account.email, 'name': account.name, 'phone': account.phone,
        'nickname': account.app_user.nickname,
        'photo_url': request.build_absolute_uri(account.photo.url) if account.photo else None,
        'favorite_league': ref(league, sport=league.sport, sim_code=league.sim_code) if league else None,
        'favorite_club': ref(account.favorite_club),
        'favorite_player': ref(account.favorite_player),
        'favorite_team_id': account.app_user.favorite_team_id,
        'sports': sports_of(account),
    }


@api_view(['POST'])
def email_request(request):
    email = _email(request.data)
    if Account.objects.filter(email=email).exists():
        raise ValidationError({'email': '이미 가입된 이메일입니다'})
    send_code(email)
    return Response({'sent': True})


@api_view(['POST'])
def email_verify(request):
    email = _email(request.data)
    code = _text(request.data, 'code', '인증번호', 6)
    return Response({'verification_token': verify_code(email, code)})


@api_view(['POST'])
def phone_request(request):
    account = account_from_request(request, required=True)
    send_phone_code(account, _phone(request.data))
    return Response({'sent': True})


@api_view(['POST'])
def phone_verify(request):
    account = account_from_request(request, required=True)
    phone = _phone(request.data)
    code = _text(request.data, 'code', '인증번호', 6)
    return Response({'verification_token': verify_code(phone_key(account, phone), code)})


def _change_contacts(data, account):
    """이메일·전화번호는 새 값으로 받은 인증번호를 확인한 경우에만 바꾼다."""
    if 'email' in data:
        email = _email(data)
        if email != account.email:
            if Account.objects.filter(email=email).exists():
                raise ValidationError({'email': '이미 가입된 이메일입니다'})
            if not consume_token(email, data.get('email_verification_token')):
                raise ValidationError({'email': '새 이메일 인증을 먼저 완료해 주세요'})
            account.email = email
    if 'phone' in data:
        phone = _phone(data)
        if phone != account.phone:
            if not consume_token(phone_key(account, phone), data.get('phone_verification_token')):
                raise ValidationError({'phone': '새 전화번호 인증을 먼저 완료해 주세요'})
            account.phone = phone


@api_view(['POST'])
def signup(request):
    data = request.data
    email = _email(data)
    name = _text(data, 'name', '이름', 50)
    nickname = _text(data, 'nickname', '닉네임', 30)
    phone = _phone(data)
    password = _new_password(data)
    token = data.get('verification_token')
    row = EmailVerification.objects.filter(email=email).first()
    if not row or not token or row.token_digest != digest(str(token)):
        raise ValidationError({'email': '이메일 인증을 먼저 완료해 주세요'})
    try:
        with transaction.atomic():
            user = claim_app_user(request.headers.get('X-Device-Id', ''))
            user.nickname = nickname
            user.save()
            account = Account(email=email, name=name, phone=phone, password=make_password(password), app_user=user)
            _preferences(data, account)
            _sports(data, account)
            account.save()
            apply_preferences(account)
            row.delete()
    except IntegrityError:
        raise ValidationError({'email': '이미 가입된 이메일입니다'})
    return Response({'token': issue_token(account), 'account': account_json(request, account)}, status=201)


@api_view(['POST'])
def password_request(request):
    email = _email(request.data)
    if not Account.objects.filter(email=email).exists():
        raise ValidationError({'email': '가입되지 않은 이메일입니다'})
    send_code(email)
    return Response({'sent': True})


@api_view(['POST'])
def password_reset(request):
    """인증번호 확인(auth/email/verify/)으로 받은 토큰으로 새 비밀번호를 설정한다."""
    email = _email(request.data)
    password = _new_password(request.data)  # 형식 오류면 토큰을 쓰지 않는다
    with transaction.atomic():
        # 로그인과 같은 계정 행을 잠가, 옛 비밀번호로 만든 로그인이 남지 않게 한다
        account = Account.objects.select_for_update().filter(email=email).first()
        if not account or not consume_token(email, request.data.get('verification_token')):
            raise ValidationError({'email': '이메일 인증을 먼저 완료해 주세요'})
        account.password = make_password(password)
        account.save(update_fields=['password'])
        account.tokens.all().delete()  # 다른 기기의 로그인도 모두 해제
    cache.delete(f'login-fail:{digest(email)}')
    return Response({'ok': True})


@api_view(['POST'])
def login(request):
    email = _email(request.data)
    password = _text(request.data, 'password', '비밀번호', 128)
    key = f'login-fail:{digest(email)}'
    fails = cache.get(key, 0)
    if fails >= MAX_LOGIN_FAILS:
        raise Throttled(detail='로그인 시도가 너무 많습니다. 10분 뒤에 다시 시도해 주세요')
    with transaction.atomic():
        # 비밀번호 확인부터 토큰 발급까지 잠가, 그 사이에 재설정이 끼어들지 못하게 한다
        account = Account.objects.select_for_update().filter(email=email).first()
        if not account or not check_password(password, account.password):
            cache.set(key, fails + 1, 600)
            raise ValidationError({'password': '이메일 또는 비밀번호가 올바르지 않습니다'})
        token = issue_token(account)
    cache.delete(key)
    return Response({'token': token, 'account': account_json(request, account)})


@api_view(['POST'])
def logout(request):
    account_from_request(request, required=True)
    AuthToken.objects.filter(digest=digest(request.headers['Authorization'][6:])).delete()
    # 로그아웃한 기기로 이전 계정의 푸시가 가지 않도록 토큰 연결을 끊는다
    from community.models import DeviceToken
    DeviceToken.objects.filter(user__device_id=request.headers.get('X-Device-Id', '')).delete()
    return Response({'ok': True})


@api_view(['GET', 'PATCH'])
@parser_classes([JSONParser, MultiPartParser, FormParser])
def me(request):
    account = account_from_request(request, required=True)
    if request.method == 'PATCH':
        try:
            with transaction.atomic():
                _update(request, account)
        except IntegrityError:
            raise ValidationError({'email': '이미 가입된 이메일입니다'})
    return Response(account_json(request, account))


def _update(request, account):
    data = request.data
    if 'nickname' in data:
        account.app_user.nickname = _text(data, 'nickname', '닉네임', 30)
        account.app_user.save(update_fields=['nickname'])
    if 'name' in data:
        account.name = _text(data, 'name', '이름', 50)
    _change_contacts(data, account)
    _preferences(data, account)
    _sports(data, account)
    photo = request.FILES.get('photo')
    if photo:
        if photo.size > MAX_PHOTO:
            raise ValidationError({'photo': '5MB 이하의 이미지만 올릴 수 있습니다'})
        try:
            image = serializers.ImageField().to_internal_value(photo)
        except (serializers.ValidationError, DjangoValidationError):
            raise ValidationError({'photo': '이미지 파일이 아닙니다'})
        ext = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}.get(image.image.format)
        if not ext:
            raise ValidationError({'photo': 'JPG, PNG, WEBP 만 지원합니다'})
        if account.photo:
            account.photo.delete(save=False)
        photo.seek(0)
        account.photo.save(f'{digest(account.email)[:16]}.{ext}', photo, save=False)
    # password 는 제외: 동시에 재설정한 비밀번호를 옛 값으로 되돌리지 않는다
    # sports 는 요청에 있을 때만: 생략한 요청이 옛 목록을 덮어쓰지 않는다
    account.save(update_fields=['email', 'name', 'phone', 'favorite_league', 'favorite_club',
                                'favorite_player', 'photo', *(['sports'] if 'sports' in data else [])])
    apply_preferences(account)
