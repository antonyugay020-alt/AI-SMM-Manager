"""rc13: backup models on Kie and exit/launch fixes from the owner rc12 run (23.12.2026)."""
import os
import unittest
from unittest import mock

import central_dialogue_transport as cdt
import claude_route
import qt_worker_lifecycle as qwl
import text_providers as tp
from provider_errors import ProviderHTTPError


def _err(status, code=''):
    exc = ProviderHTTPError('anthropic API', status)
    exc.provider_error_code = code
    return exc


def _keys(kie='kie-test', anthropic=''):
    return lambda provider, environ=None: {'kie': kie, 'anthropic': anthropic}.get(provider, '')


class OutageDetection(unittest.TestCase):
    def test_stream_api_error_inside_200_is_outage(self):
        self.assertTrue(tp.is_provider_outage(_err(200, 'api_error')))
        self.assertTrue(tp.is_provider_outage(_err(200, 'overloaded_error')))
        self.assertTrue(tp.is_provider_outage(_err(503)))

    def test_client_errors_are_not_outages(self):
        self.assertFalse(tp.is_provider_outage(_err(400, 'invalid_request_error')))
        self.assertFalse(tp.is_provider_outage(_err(200, 'invalid_request_error')))


class ClaudeBackupOnKie(unittest.TestCase):
    def setUp(self):
        for target, value in (('claude_route._key', _keys()),
                              ('cloud_credentials.get_api_key', _keys()),
                              ('diagnostic_report.record_model_event', lambda *a, **k: None),
                              ('time.sleep', lambda s: None)):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_same_family_backup_answers_after_api_error(self):
        calls = []

        def fake(provider, model_id, messages, timeout, api_key, temperature, response_format=None, route='direct'):
            calls.append(model_id)
            if model_id == 'claude-sonnet-5-5':
                raise _err(200, 'api_error')
            return 'текст резервной модели', {'output_tokens': 5}

        with mock.patch.object(tp, '_chat_request', fake):
            result = tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}])
        self.assertEqual(calls, ['claude-sonnet-5-5', 'claude-sonnet-5'])
        self.assertEqual(result['message']['content'], 'текст резервной модели')
        self.assertEqual(result['usage']['served_model'], 'claude-sonnet-5')

    def test_backup_down_too_falls_back_to_pause_retry(self):
        calls = []

        def fake(provider, model_id, messages, timeout, api_key, temperature, response_format=None, route='direct'):
            calls.append(model_id)
            if len(calls) < 3:
                raise _err(500)
            return 'после паузы', {}

        with mock.patch.object(tp, '_chat_request', fake):
            result = tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}],
                                  outage_pauses=(1.0, 1.0))
        self.assertEqual(calls, ['claude-sonnet-5-5', 'claude-sonnet-5', 'claude-sonnet-5-5'])
        self.assertEqual(result['message']['content'], 'после паузы')

    def test_client_error_is_not_retried(self):
        calls = []

        def fake(provider, model_id, *a, **k):
            calls.append(model_id)
            raise _err(400, 'invalid_request_error')

        with mock.patch.object(tp, '_chat_request', fake):
            with self.assertRaises(ProviderHTTPError):
                tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}])
        self.assertEqual(calls, ['claude-sonnet-5-5'])

    def test_backups_stay_in_the_claude_family(self):
        # A GPT author would be reviewed by the GPT reviewer: Q11 needs other families.
        for model, backup in claude_route.CLAUDE_KIE_BACKUPS.items():
            self.assertTrue(model.startswith('claude-') and backup.startswith('claude-'))


class ChatBackupAstra(unittest.TestCase):
    def test_chat_tries_astra_before_local_model(self):
        seen = []

        def fake_call(model, messages, **kwargs):
            seen.append(model)
            if model.startswith('anthropic/'):
                raise _err(200, 'api_error')
            return {'message': {'content': '{"ok": true}'}, 'provider': 'kie', 'model': model}

        local = mock.Mock(side_effect=AssertionError('local model must not be used'))
        env = {k: v for k, v in os.environ.items() if not k.startswith('AI_SMM_')}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch('text_providers.call_text', fake_call), \
                mock.patch('cloud_credentials.get_api_key', _keys()), \
                mock.patch('ollama_resilience.request_chat', local):
            result = cdt.request_central_dialogue(
                {'model': 'anthropic/claude-sonnet-5-5', 'messages': [{'role': 'user', 'content': 'Сделай план'}]},
                stage='test')
        self.assertEqual(seen, ['anthropic/claude-sonnet-5-5', claude_route.KIE_CHAT_BACKUP_MODEL])
        self.assertEqual(result['model'], claude_route.KIE_CHAT_BACKUP_MODEL)

    def test_astra_is_an_allowed_kie_text_model(self):
        self.assertEqual(tp.parse_cloud_model('kie/gpt-6-3-astra'), ('kie', 'gpt-6-3-astra'))


class ExitAndSave(unittest.TestCase):
    def test_wait_all_qthreads_without_threads(self):
        self.assertEqual(qwl.wait_all_qthreads(0.1), 0)

    def test_bundle_kind_routes_by_instruction(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parent / 'app.py').read_text(encoding='utf-8')
        self.assertIn("if kind=='bundle':", source)
        self.assertIn('wait_all_qthreads', source)


if __name__ == '__main__':
    unittest.main()
