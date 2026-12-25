"""1.1-rc4: one unreadable model answer no longer stops the whole project launch."""
import time
import unittest

import project_launch as L
from ollama_resilience import StructuredResponseError, _decode_response_contract


class MalformedAnswerTests(unittest.TestCase):
    def test_owner_run_error_is_recognized(self):
        self.assertTrue(L.is_malformed_answer(
            'создание порученного материала: Invalid control character at: line 1 column 79 (char 78)'))
        self.assertTrue(L.is_malformed_answer('anthropic вернул ответ без текста'))
        self.assertFalse(L.is_malformed_answer('Не задан ключ Claude'))
        self.assertFalse(L.is_malformed_answer('anthropic: API HTTP 500'))

    def test_step_is_retried_once_soon_then_stops(self):
        from test_rc2_project_launch import FakeStudio
        s = FakeStudio()
        launcher = L.ProjectLauncher(s)
        launcher._start_timer = lambda: None
        launcher.start('p1', L.build_steps(('strategy', 'plans')))
        s.last_task_error = 'создание порученного материала: Invalid control character at: line 1 column 79 (char 78)'
        before = time.monotonic()
        s.finish('failed')
        launcher.poll()
        self.assertTrue(launcher.active)
        self.assertIn('не удалось прочитать', s.chat[-1][1])
        self.assertLessEqual(launcher.retry_at - before, L.ProjectLauncher.MALFORMED_RETRY_S + 1)
        sent = len(s.sent)
        launcher.retry_at = 0
        launcher.poll()
        self.assertEqual(len(s.sent), sent + 1)
        s.finish('failed')
        launcher.poll()
        self.assertFalse(launcher.active)

    def test_decode_error_keeps_the_real_cause(self):
        result = {'message': {'role': 'assistant', 'content': '{"text": "ok", }'}}
        payload = {'format': {'type': 'object', 'properties': {'text': {'type': 'string'}}}}
        with self.assertRaises(StructuredResponseError) as ctx:
            _decode_response_contract(result, payload, 'проверка', require_json=True)
        self.assertIn('без строгого разбора', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
