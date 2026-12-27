"""rc16: room for Claude's thinking plus a long document (owner rc15 run, 23.12.2026)."""
import unittest
from types import SimpleNamespace
from unittest import mock

import text_providers as tp


class WriterTokenLimit(unittest.TestCase):
    def test_writers_get_a_large_limit(self):
        for model in ('claude-sonnet-5-5', 'claude-opus-5-5', 'claude-sonnet-5'):
            self.assertEqual(tp.anthropic_max_tokens(model), 64000)
        self.assertEqual(tp.anthropic_max_tokens('claude-haiku-5-5'), 16000)

    def test_request_sends_the_writer_limit(self):
        sent = {}

        def final_message(api, **params):
            sent.update(params)
            return SimpleNamespace(stop_reason='end_turn', content=[SimpleNamespace(type='text', text='готово')],
                                   usage=None, model=params['model'])

        with mock.patch('claude_route.final_message', final_message), \
                mock.patch.object(tp, '_make_anthropic_client',
                                  lambda *a: SimpleNamespace(messages=None, beta=SimpleNamespace(messages=None))), \
                mock.patch('diagnostic_report.record_model_event', lambda *a, **k: None):
            tp._anthropic_request('claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}], 60, 'k', route='kie')
        self.assertEqual(sent['max_tokens'], 64000)


class NoOpenAIWithoutOptIn(unittest.TestCase):
    """Owner 24.12.2026: $16 billed on OpenAI. The chat must never go there by default."""

    def test_default_chat_model_is_local(self):
        import central_dialogue_transport as cdt
        from local_chat import default_model
        self.assertEqual(cdt.default_central_model({}), default_model())
        self.assertEqual(cdt.default_central_model({'OPENAI_API_KEY': 'sk-test'}), default_model())
        self.assertFalse(default_model().startswith(('openai/', 'anthropic/', 'kie/')))

    def test_openai_text_call_is_blocked_without_opt_in(self):
        import urllib.request
        with mock.patch.object(urllib.request, 'urlopen', side_effect=AssertionError('must not send')):
            with self.assertRaises(RuntimeError) as ctx:
                tp.call_text('openai/gpt-5', [{'role': 'user', 'content': 'x'}],
                             environ={'OPENAI_API_KEY': 'sk-test'})
        self.assertIn('OpenAI выключены', str(ctx.exception))

    def test_local_assistant_models_do_not_use_openai(self):
        import assistant_cloud
        with mock.patch.object(assistant_cloud, 'anthropic_key_present', lambda environ=None: False):
            models = assistant_cloud.assistant_models(None, 'p', environ={'OPENAI_API_KEY': 'sk-test'})
        self.assertFalse(models['central'].startswith('openai/'))


if __name__ == '__main__':
    unittest.main()
