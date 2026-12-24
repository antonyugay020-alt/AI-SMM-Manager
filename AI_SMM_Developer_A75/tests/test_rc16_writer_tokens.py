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


if __name__ == '__main__':
    unittest.main()
