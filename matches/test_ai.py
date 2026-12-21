import io
import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from matches import ai

DRAFT = '12분 리버풀 득점 (1-0). 리버풀의 우승 확률이 3.4%p 상승했습니다.'


def _res(text):
    return io.BytesIO(json.dumps({'candidates': [{'content': {'parts': [{'text': text}]}}]}).encode())


@override_settings(AI_API_KEY='k', AI_MODEL='m', AI_TIMEOUT=1)
class AiRewriteTests(SimpleTestCase):
    def test_no_key_skips_call(self):
        with override_settings(AI_API_KEY=''), mock.patch('urllib.request.urlopen') as m:
            self.assertIsNone(ai.rewrite(DRAFT))
            m.assert_not_called()

    def test_success(self):
        out = '12분 리버풀이 선제골(1-0)을 넣어 우승 확률이 3.4%p 올랐습니다.'
        with mock.patch('urllib.request.urlopen', return_value=_res(out)) as m:
            self.assertEqual(ai.rewrite(DRAFT), out)
            req = m.call_args.args[0]
            self.assertEqual(req.get_header('X-goog-api-key'), 'k')

    def test_failure_returns_none(self):
        with mock.patch('urllib.request.urlopen', side_effect=OSError('down')):
            self.assertIsNone(ai.rewrite(DRAFT))

    def test_rejects_changed_numbers(self):
        with mock.patch('urllib.request.urlopen', return_value=_res('리버풀 우승 확률이 5%p 올랐습니다.')):
            self.assertIsNone(ai.rewrite(DRAFT))

    def test_rejects_extra_or_partial_numbers(self):
        for bad in ('12분 리버풀 1-0, 우승 확률이 13.4%p 상승했습니다.',
                    '12분 리버풀 1-0, 우승 확률이 3.4%p 상승했고 2위로 올랐습니다.'):
            with mock.patch('urllib.request.urlopen', return_value=_res(bad)):
                self.assertIsNone(ai.rewrite(DRAFT))

    def test_rejects_too_long(self):
        with mock.patch('urllib.request.urlopen', return_value=_res('12분 1-0 3.4%p ' + '가' * 500)):
            self.assertIsNone(ai.rewrite(DRAFT))
