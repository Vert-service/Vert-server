import io
import json
import re
import shutil
import tempfile
import threading
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone
from PIL import Image

from accounts.models import Account, AuthToken, EmailVerification
from accounts.services import consume_token, digest, sim_team_for
from catalog.models import CatalogLeague, Club
from community.models import AppUser

D = {'X-Device-Id': 'device-abc-12345'}
MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=MEDIA, SOLAPI_API_KEY='', SOLAPI_API_SECRET='', SOLAPI_SENDER='')
class AuthTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', verbosity=0)
        cls.league = CatalogLeague.objects.create(qid='Q9448', sport='football', name='프리미어리그', sim_code='EPL')
        cls.club = Club.objects.create(qid='Q9617', name='아스널 FC', name_en='Arsenal F.C.')
        cls.club.leagues.add(cls.league)

    def setUp(self):
        cache.clear()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(MEDIA, ignore_errors=True)
        super().tearDownClass()

    def post(self, path, body, headers=D):
        return self.client.post(f'/api/auth/{path}/', body, content_type='application/json', headers=headers)

    def verify(self, email='a@example.com'):
        self.assertEqual(self.post('email/request', {'email': email}).status_code, 200)
        code = re.search(r'\d{6}', mail.outbox[-1].body).group()
        return self.post('email/verify', {'email': email, 'code': code}).json()['verification_token']

    def signup(self, **extra):
        body = {'email': 'a@example.com', 'name': '홍길동', 'phone': '010-1234-5678', 'nickname': '길동',
                'password': 'Str0ng!pass99', 'verification_token': self.verify(), **extra}
        return self.post('signup', body)

    def test_signup_without_preferences_keeps_device_history(self):
        self.client.get('/api/me/', headers=D)
        anonymous = AppUser.objects.get(device_id=D['X-Device-Id'])
        r = self.signup()
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Account.objects.get().app_user_id, anonymous.id)
        self.assertIsNone(r.json()['account']['favorite_club'])
        # 로그인 상태에서는 계정 유저, 로그아웃(토큰 없음) 상태에서는 새 익명 유저
        token = r.json()['token']
        mine = self.client.get('/api/me/', headers={**D, 'Authorization': f'Token {token}'}).json()
        self.assertEqual(mine['id'], anonymous.id)
        self.assertNotEqual(self.client.get('/api/me/', headers=D).json()['id'], anonymous.id)

    def test_favorite_club_maps_to_sim_team(self):
        r = self.signup(favorite_league_id=self.league.id, favorite_club_id=self.club.id).json()
        self.assertIsNotNone(r['account']['favorite_team_id'])
        self.assertEqual(sim_team_for(self.club).short_name, 'ARS')

    def test_signup_requires_verified_email(self):
        r = self.post('signup', {'email': 'b@example.com', 'name': 'a', 'phone': '01012345678', 'nickname': 'n',
                                 'password': 'Str0ng!pass99', 'verification_token': 'x'})
        self.assertEqual(r.status_code, 400)

    def test_wrong_code_and_resend_limit(self):
        self.post('email/request', {'email': 'c@example.com'})
        self.assertEqual(self.post('email/request', {'email': 'c@example.com'}).status_code, 429)
        code = re.search(r'\d{6}', mail.outbox[-1].body).group()
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(5):
            self.assertEqual(self.post('email/verify', {'email': 'c@example.com', 'code': wrong}).status_code, 400)
        self.assertEqual(self.post('email/verify', {'email': 'c@example.com', 'code': code}).status_code, 400)

    def test_login_logout_and_photo(self):
        self.signup()
        self.assertEqual(self.post('login', {'email': 'a@example.com', 'password': 'nope-nope-1'}).status_code, 400)
        token = self.post('login', {'email': 'a@example.com', 'password': 'Str0ng!pass99'}).json()['token']
        auth = {'Authorization': f'Token {token}'}
        buffer = io.BytesIO()
        Image.new('RGB', (4, 4)).save(buffer, 'PNG')
        from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
        body = encode_multipart(BOUNDARY, {'photo': SimpleUploadedFile('p.png', buffer.getvalue(), 'image/png')})
        r = self.client.patch('/api/auth/me/', body, content_type=MULTIPART_CONTENT, headers=auth)
        self.assertEqual(r.status_code, 200)
        self.assertIn('/media/profiles/', r.json()['photo_url'])
        bad = encode_multipart(BOUNDARY, {'photo': SimpleUploadedFile('p.png', b'not-image', 'image/png')})
        self.assertEqual(self.client.patch('/api/auth/me/', bad, content_type=MULTIPART_CONTENT, headers=auth).status_code, 400)
        self.assertEqual(self.post('logout', {}, headers=auth).status_code, 200)
        self.assertEqual(self.client.get('/api/auth/me/', headers=auth).status_code, 403)

    def test_logout_revokes_push_tokens(self):
        from community.models import AppUser, DeviceToken
        headers = self._join()
        user = AppUser.objects.create(device_id=D['X-Device-Id'])
        DeviceToken.objects.create(user=user, token='tok-logout')
        self.assertEqual(self.post('logout', {}, headers=headers).status_code, 200)
        self.assertFalse(DeviceToken.objects.filter(token='tok-logout').exists())

    def _join(self):
        code = self._code('a@example.com')
        token = self.post('email/verify', {'email': 'a@example.com', 'code': code}).json()['verification_token']
        r = self.post('signup', {'email': 'a@example.com', 'verification_token': token, 'name': '홍길동',
                                 'nickname': '길동', 'phone': '010-1111-2222', 'password': 'Vert-pass-2026!'})
        return {**D, 'Authorization': f"Token {r.json()['token']}"}

    def _code(self, email):
        self.post('email/request', {'email': email})
        return re.search(r'\d{6}', mail.outbox[-1].body).group()

    def _patch(self, headers, body):
        return self.client.patch('/api/auth/me/', body, content_type='application/json', headers=headers)

    def test_change_email_requires_code(self):
        headers = self._join()
        body = {'email': 'b@example.com', 'nickname': '새이름'}
        self.assertEqual(self._patch(headers, body).status_code, 400)
        self.assertEqual(Account.objects.get().app_user.nickname, '길동')  # 실패하면 아무것도 바꾸지 않음
        code = self._code('b@example.com')
        token = self.post('email/verify', {'email': 'b@example.com', 'code': code}).json()['verification_token']
        r = self._patch(headers, {**body, 'email_verification_token': token})
        self.assertEqual((r.status_code, r.json()['email'], r.json()['nickname']), (200, 'b@example.com', '새이름'))

    @override_settings(DEBUG=True)
    def test_change_phone_requires_code(self):
        headers = self._join()
        self.assertEqual(self._patch(headers, {'phone': '010-1111-2222'}).status_code, 200)  # 같은 번호는 인증 불필요
        self.assertEqual(self._patch(headers, {'phone': '010-3333-4444'}).status_code, 400)
        with mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            self.post('phone/request', {'phone': '010-3333-4444'}, headers)
        code = re.search(r'인증번호 (\d{6})', out.getvalue()).group(1)
        token = self.post('phone/verify', {'phone': '01033334444', 'code': code}, headers).json()['verification_token']
        r = self._patch(headers, {'phone': '010-3333-4444', 'phone_verification_token': token})
        self.assertEqual(r.json()['phone'], '01033334444')

    def test_phone_code_requires_login_and_sms_service(self):
        self.assertIn(self.post('phone/request', {'phone': '010-3333-4444'}).status_code, (401, 403))
        headers = self._join()
        self.assertEqual(self.post('phone/request', {'phone': '010-3333-4444'}, headers).status_code, 500)

    def test_verification_token_is_consumed_once(self):
        now = timezone.now()
        EmailVerification.objects.create(email='c@example.com', code_hash='x', sent_at=now, window_start=now,
                                         expires=now + timedelta(minutes=10), token_digest=digest('token'))
        self.assertFalse(consume_token('c@example.com', 'wrong'))
        self.assertTrue(consume_token('c@example.com', 'token'))
        self.assertFalse(consume_token('c@example.com', 'token'))

    @override_settings(DEBUG=False, SOLAPI_API_KEY='key', SOLAPI_API_SECRET='secret', SOLAPI_SENDER='0200000000')
    def test_production_phone_code_is_sent_by_sms(self):
        headers = self._join()
        response = io.BytesIO(b'{"failedMessageList": []}')
        with mock.patch('urllib.request.urlopen', return_value=response) as send:
            self.assertEqual(self.post('phone/request', {'phone': '010-3333-4444'}, headers).status_code, 200)
        request = send.call_args.args[0]
        self.assertRegex(request.get_header('Authorization'), r'^HMAC-SHA256 apiKey=key, date=.+, salt=.+, signature=[0-9a-f]{64}$')
        message = json.loads(request.data)['messages'][0]
        self.assertEqual((message['to'], message['from']), ('01033334444', '0200000000'))
        code = re.search(r'\d{6}', message['text']).group()
        r = self.post('phone/verify', {'phone': '01033334444', 'code': code}, headers)
        self.assertIn('verification_token', r.json())

    @override_settings(DEBUG=False, SOLAPI_API_KEY='key', SOLAPI_API_SECRET='secret', SOLAPI_SENDER='0200000000')
    def test_sms_failure_can_be_retried(self):
        headers = self._join()
        with mock.patch('urllib.request.urlopen', side_effect=OSError), self.assertLogs('accounts.sms', 'ERROR'):
            self.assertEqual(self.post('phone/request', {'phone': '010-3333-4444'}, headers).status_code, 500)
        self.assertFalse(EmailVerification.objects.filter(email__startswith='sms:').exists())

    def test_password_reset(self):
        headers = self._join()
        EmailVerification.objects.all().delete()  # 재요청 대기 시간 없이 시험
        self.assertEqual(self.post('password/request', {'email': 'none@example.com'}).status_code, 400)
        self.assertEqual(self.post('password/request', {'email': 'a@example.com'}).status_code, 200)
        code = re.search(r'\d{6}', mail.outbox[-1].body).group()
        token = self.post('email/verify', {'email': 'a@example.com', 'code': code}).json()['verification_token']
        body = {'email': 'a@example.com', 'verification_token': token}
        self.assertEqual(self.post('password/reset', {**body, 'password': '123'}).status_code, 400)
        self.assertEqual(self.post('password/reset', {**body, 'password': 'New-pass-2026!'}).status_code, 200)
        self.assertEqual(self.post('password/reset', {**body, 'password': 'Other-pass-2026!'}).status_code, 400)
        self.assertIn(self.client.get('/api/auth/me/', headers=headers).status_code, (401, 403))
        self.assertEqual(self.post('login', {'email': 'a@example.com', 'password': 'Vert-pass-2026!'}).status_code, 400)
        self.assertEqual(self.post('login', {'email': 'a@example.com', 'password': 'New-pass-2026!'}).status_code, 200)


@skipUnlessDBFeature('has_select_for_update')
class PasswordResetRaceTests(TransactionTestCase):
    """동시에 실행해야 해서 실제 커밋이 필요한 TransactionTestCase 를 쓴다."""

    def test_reset_revokes_session_from_concurrent_login(self):
        cache.clear()
        user = AppUser.objects.create(device_id='race-device', nickname='race')
        Account.objects.create(email='race@example.com', name='a', phone='01000000000', app_user=user,
                               password=make_password('Old-pass-2026!'))
        now = timezone.now()
        EmailVerification.objects.create(email='race@example.com', code_hash='x', sent_at=now, window_start=now,
                                         expires=now + timedelta(minutes=10), token_digest=digest('token'))
        checked, release, status = threading.Event(), threading.Event(), {}

        def slow_check(password, hashed):
            checked.set()
            release.wait(10)
            return check_password(password, hashed)

        def post(path, body):
            try:
                status[path] = Client().post(f'/api/auth/{path}/', body, content_type='application/json').status_code
            finally:
                connection.close()

        login = threading.Thread(target=post, args=('login', {'email': 'race@example.com', 'password': 'Old-pass-2026!'}))
        reset = threading.Thread(target=post, args=('password/reset', {
            'email': 'race@example.com', 'verification_token': 'token', 'password': 'New-pass-2026!'}))
        with mock.patch('accounts.views.check_password', slow_check):
            login.start()
            self.assertTrue(checked.wait(10))
            reset.start()
            reset.join(2)  # 로그인이 끝날 때까지 기다려야 한다
            release.set()
            login.join(10)
            reset.join(10)
        self.assertEqual(status, {'login': 200, 'password/reset': 200})
        self.assertFalse(AuthToken.objects.exists())
