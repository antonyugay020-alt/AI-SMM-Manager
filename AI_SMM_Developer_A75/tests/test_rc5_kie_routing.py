"""rc5: Claude through Kie with streaming, GPT through Kie as the cheap second voice (Q29)."""
import io
import json
import os
import sqlite3
import unittest
import urllib.error
from types import SimpleNamespace
from unittest import mock

import ai_mode_panel as M
import assistant_cloud as ac
import assistant_research as ar
import claude_route as cr
import text_providers as tp
import usage_ledger as ul
from generic_text_review import select_reviewer_models, validate_model_assignments
from provider_errors import ProviderHTTPError

NOKEY = {'AI_SMM_DISABLE_KEYRING': '1'}
KIE = dict(NOKEY, KIE_AI_API_KEY='kie-test')
# 26.12.2026: the owner's own Anthropic key is a reserve used only with consent.
DIRECT_NO_CONSENT = dict(NOKEY, ANTHROPIC_API_KEY='sk-ant-test')
DIRECT = dict(DIRECT_NO_CONSENT, AI_SMM_ALLOW_DIRECT_FALLBACK='1')
BOTH = dict(KIE, ANTHROPIC_API_KEY='sk-ant-test', AI_SMM_ALLOW_DIRECT_FALLBACK='1')


def _message(text='Готово', model='claude-sonnet-5-5'):
    return SimpleNamespace(stop_reason='end_turn', stop_details=None, model=model,
                           content=[SimpleNamespace(type='text', text=text)],
                           usage=SimpleNamespace(input_tokens=1000, output_tokens=2000,
                                                 cache_read_input_tokens=0, cache_creation_input_tokens=0))


class StreamingClient:
    """Records whether the reply was taken through stream() or create()."""

    def __init__(self, message=None):
        self.calls = []
        self.message = message or _message()
        self.messages = self._api('messages')
        self.beta = SimpleNamespace(messages=self._api('beta'))

    def _api(self, kind):
        client = self

        class Stream:
            def __init__(self, params):
                self.params = params

            def __enter__(self):
                client.calls.append((kind, 'stream', self.params))
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return client.message

        def create(**params):
            client.calls.append((kind, 'create', params))
            return client.message
        return SimpleNamespace(stream=lambda **params: Stream(params), create=create)


class RouteTests(unittest.TestCase):
    def test_route_choice(self):
        self.assertEqual(cr.claude_credentials(NOKEY), (None, ''))
        self.assertEqual(cr.claude_credentials(KIE), ('kie', 'kie-test'))
        self.assertEqual(cr.claude_credentials(DIRECT), ('direct', 'sk-ant-test'))
        self.assertEqual(cr.claude_credentials(DIRECT_NO_CONSENT), (None, ''))   # a saved key is not consent
        self.assertEqual(cr.claude_route(dict(DIRECT_NO_CONSENT, AI_SMM_CLAUDE_ROUTE='direct')), None)
        self.assertEqual(cr.claude_route(BOTH), 'kie')                     # cheaper path first
        self.assertEqual(cr.claude_route(dict(BOTH, AI_SMM_CLAUDE_ROUTE='direct')), 'direct')
        self.assertEqual(cr.claude_route(dict(KIE, AI_SMM_CLAUDE_ROUTE='direct')), 'kie')
        self.assertTrue(ac.anthropic_key_present(KIE))
        self.assertEqual(cr.billing_provider(KIE), 'kie')
        self.assertEqual(cr.billing_provider(DIRECT), 'anthropic')

    def test_kie_client_points_at_kie_with_bearer_token(self):
        client = cr.make_client('kie-test', 30, 'kie')
        self.assertEqual(str(client.base_url).rstrip('/'), cr.KIE_CLAUDE_BASE_URL)
        self.assertEqual(client.auth_token, 'kie-test')
        self.assertIsNone(client.api_key)
        direct = cr.make_client('sk-ant-test', 30, 'direct')
        self.assertIn('anthropic.com', str(direct.base_url))

    def test_final_message_streams_and_falls_back_to_create(self):
        client = StreamingClient()
        cr.final_message(client.messages, model='m')
        self.assertEqual(client.calls[-1][:2], ('messages', 'stream'))
        plain = SimpleNamespace(create=lambda **kw: 'created')
        self.assertEqual(cr.final_message(plain, model='m'), 'created')


class ClaudeThroughKieTests(unittest.TestCase):
    def setUp(self):
        ul.reset_memory_for_tests()

    tearDown = setUp

    def test_call_text_streams_through_kie_and_bills_kie(self):
        client = StreamingClient()
        with mock.patch.object(tp, '_make_anthropic_client', return_value=client) as factory:
            result = tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'Стратегия'}],
                                  environ=KIE)
        self.assertEqual(factory.call_args.args, ('kie-test', 180, 'kie'))
        kind, how, params = client.calls[0]
        self.assertEqual((kind, how), ('beta', 'stream'))            # no 60-second cut-off
        self.assertEqual(params['fallbacks'], 'default')
        self.assertEqual(result['message']['content'], 'Готово')
        entry = ul.entries()[-1]
        self.assertEqual(entry['provider'], 'kie')
        self.assertAlmostEqual(entry['cost_usd'], (1000 * 0.80 + 2000 * 4.00) / 1_000_000)

    def test_direct_route_still_works(self):
        client = StreamingClient(_message(model='claude-haiku-5-5'))
        with mock.patch.object(tp, '_make_anthropic_client', return_value=client) as factory:
            tp.call_text('anthropic/claude-haiku-5-5', [{'role': 'user', 'content': 'x'}], environ=DIRECT)
        self.assertEqual(factory.call_args.args[2], 'direct')
        self.assertEqual(client.calls[0][:2], ('messages', 'stream'))
        self.assertEqual(ul.entries()[-1]['provider'], 'anthropic')

    def test_direct_key_without_consent_sends_nothing(self):
        client = StreamingClient()
        with mock.patch.object(tp, '_make_anthropic_client', return_value=client):
            with self.assertRaisesRegex(RuntimeError, 'Разрешить резерв'):
                tp.call_text('anthropic/claude-haiku-5-5', [{'role': 'user', 'content': 'x'}], environ=DIRECT_NO_CONSENT)
        self.assertEqual(client.calls, [])

    def test_no_key_sends_nothing(self):
        client = StreamingClient()
        with mock.patch.object(tp, '_make_anthropic_client', return_value=client):
            with self.assertRaises(RuntimeError):
                tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}], environ=NOKEY)
        self.assertEqual(client.calls, [])

    def test_research_through_kie_has_no_per_search_fee(self):
        message = _message('Советы')
        message.usage.server_tool_use = SimpleNamespace(web_search_requests=3)
        client = StreamingClient(message)
        with mock.patch.object(ar, '_make_anthropic_client', return_value=client), \
                mock.patch.dict(os.environ, KIE, clear=False), \
                mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': ''}):
            result = ar.research('Как вести аптеку?', {'name': 'Аптека'})
        self.assertEqual(client.calls[0][:2], ('beta', 'stream'))
        self.assertEqual(result['searches'], 3)
        self.assertAlmostEqual(result['cost_usd'], round((1000 * 0.80 + 2000 * 4.00) / 1_000_000, 4))
        self.assertEqual(ul.entries()[-1]['provider'], 'kie')


class KieResponsesTests(unittest.TestCase):
    def setUp(self):
        ul.reset_memory_for_tests()

    tearDown = setUp

    def _urlopen(self, payload, sent):
        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake(req, timeout=None):
            sent.update(url=req.full_url, body=json.loads(req.data), auth=req.headers.get('Authorization'))
            return Response(json.dumps(payload).encode('utf-8'))
        return fake

    def test_parse_allows_only_checked_kie_models(self):
        self.assertEqual(tp.parse_cloud_model('kie/gpt-6-2-sol'), ('kie', 'gpt-6-2-sol'))
        with self.assertRaises(ValueError):
            tp.parse_cloud_model('kie/grok-4-7')

    def test_gpt_request_shape_json_and_exact_credits(self):
        sent = {}
        payload = {'output': [{'type': 'message', 'content': [
            {'type': 'output_text', 'text': 'Вот: {"pass": false, "issues": ["обещание"]}'}]}],
            'usage': {'input_tokens': 120, 'output_tokens': 60}, 'credits_consumed': 0.11}
        with mock.patch('urllib.request.urlopen', self._urlopen(payload, sent)):
            out = tp.call_text('kie/gpt-6-2-sol', [{'role': 'system', 'content': 'Ты редактор'},
                                                   {'role': 'user', 'content': 'Проверь'}],
                               response_format='json_object', environ=KIE)
        self.assertEqual(sent['url'], cr.KIE_RESPONSES_URL)
        self.assertEqual(sent['auth'], 'Bearer kie-test')
        self.assertEqual(sent['body']['model'], 'gpt-6-2-sol')
        self.assertFalse(sent['body']['stream'])
        self.assertEqual([p['role'] for p in sent['body']['input']], ['system', 'user', 'system'])
        self.assertEqual(json.loads(out['message']['content']), {'pass': False, 'issues': ['обещание']})
        entry = ul.entries()[-1]
        self.assertEqual((entry['provider'], entry['model']), ('kie', 'gpt-6-2-sol'))
        self.assertAlmostEqual(entry['cost_usd'], 0.11 * ul.KIE_USD_PER_CREDIT)

    def test_kie_error_in_body_is_a_provider_error(self):
        sent = {}
        payload = {'code': 503, 'msg': 'The model is temporarily unavailable'}
        with mock.patch('urllib.request.urlopen', self._urlopen(payload, sent)):
            with self.assertRaises(ProviderHTTPError) as ctx:
                tp.call_text('kie/gpt-6-2-sol', [{'role': 'user', 'content': 'x'}], environ=KIE)
        self.assertEqual(ctx.exception.status_code, 503)

    def test_missing_kie_key_sends_nothing(self):
        with mock.patch('urllib.request.urlopen', side_effect=AssertionError('sent')):
            with self.assertRaises(RuntimeError):
                tp.call_text('kie/gpt-6-2-sol', [{'role': 'user', 'content': 'x'}], environ=NOKEY)


class AssistantModelsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        ac.set_cloud_consent(self.db, 'p', True)

    def test_kie_route_uses_gpt_as_second_reviewer_and_light_model(self):
        models = ac.assistant_models(self.db, 'p', KIE)
        self.assertEqual(models['route'], 'kie')
        self.assertEqual(models['review_pool'], ac.KIE_REVIEW_POOL)
        self.assertEqual(models['light'], 'kie/gpt-6-2-sol')
        self.assertEqual(models['author'], ac.AUTHOR_MODEL)

    def test_direct_route_keeps_opus(self):
        models = ac.assistant_models(self.db, 'p', DIRECT)
        self.assertEqual(models['review_pool'], ac.REVIEW_POOL)
        self.assertEqual(models['light'], ac.AUTHOR_MODEL)

    def test_kie_pool_forms_valid_independent_panel(self):
        import random
        for seed in range(20):
            assignment = select_reviewer_models(ac.AUTHOR_MODEL, candidates=list(ac.KIE_REVIEW_POOL),
                                                chooser=random.Random(seed))
            self.assertEqual(set(assignment.values()), set(ac.KIE_REVIEW_POOL))
            validate_model_assignments(ac.AUTHOR_MODEL, assignment)

    def test_mode_button_names_the_route(self):
        self.assertEqual(M.current_mode(self.db, 'p', KIE).label, '☁ Claude (Kie)')
        self.assertIn('GPT', M.current_mode(self.db, 'p', KIE).hint)
        self.assertEqual(M.current_mode(self.db, 'p', DIRECT).label, '☁ Claude')
        self.assertIn('Opus', M.current_mode(self.db, 'p', DIRECT).hint)
        self.assertEqual(M.current_mode(self.db, 'p', NOKEY).code, 'no_key')


if __name__ == '__main__':
    unittest.main()
