"""rc14: fixes from the owner rc13 self-test (23.12.2026)."""
import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

import central_dialogue_transport as cdt
import document_model as dm
import document_views as dv
from provider_errors import ProviderHTTPError


def _keys(provider, environ=None):
    return {'kie': 'kie-test'}.get(provider, '')


class LocalModeStaysLocal(unittest.TestCase):
    def _run(self, primary):
        seen = []

        def fake_call(model, messages, **kwargs):
            seen.append(model)
            if model == primary:
                raise RuntimeError('primary unavailable')
            return {'message': {'content': '{}'}, 'model': model}

        local = mock.Mock(return_value={'message': {'content': '{}'}, 'model': 'qwen3:8b'})
        env = {k: v for k, v in os.environ.items() if not k.startswith('AI_SMM_')}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch('text_providers.call_text', fake_call), \
                mock.patch('cloud_credentials.get_api_key', _keys), \
                mock.patch('ollama_resilience.request_chat', local):
            result = cdt.request_central_dialogue(
                {'model': primary, 'messages': [{'role': 'user', 'content': 'Сделай стратегию'}]}, stage='t')
        return seen, result, local

    def test_unconfigured_gpt_primary_goes_to_local_not_kie(self):
        seen, result, local = self._run('openai/gpt-5')
        self.assertEqual(seen, ['openai/gpt-5'])
        local.assert_called_once()
        self.assertEqual(result['model'], 'qwen3:8b')

    def test_claude_through_kie_still_gets_astra(self):
        seen, result, local = self._run('anthropic/claude-sonnet-5-5')
        self.assertEqual(seen, ['anthropic/claude-sonnet-5-5', 'kie/gpt-6-3-astra'])
        local.assert_not_called()


class CalendarForDayNumbers(unittest.TestCase):
    TEXT = ('| День | Формат | Тема | Подпись |\n|---|---|---|---|\n'
            '| День 1 | Reels | Знакомство | Привет |\n| День 2 | Карусель | Доставка | Везём |\n')

    def test_posts_without_dates_take_publication_dates(self):
        posts = dm.content_posts(self.TEXT)
        self.assertEqual(len(posts), 2)
        self.assertFalse(any(p.day for p in posts))
        planned = [SimpleNamespace(day=date(2026, 12, 24)), SimpleNamespace(day=date(2026, 12, 25))]
        views = dv.DocumentViews.__new__(dv.DocumentViews)
        views.studio = SimpleNamespace(db=None, current_project='p', active_document_id='d')
        with mock.patch('publication_posts.plan_posts', return_value=planned):
            dated = views._dated(posts)
        self.assertEqual([p.day for p in dated], [date(2026, 12, 24), date(2026, 12, 25)])
        self.assertTrue(dm.calendar_weeks(dated))

    def test_dated_posts_are_left_alone(self):
        posts = [dm.Post(date(2026, 12, 24), '24.12', '', '', '', {})]
        views = dv.DocumentViews.__new__(dv.DocumentViews)
        views.studio = SimpleNamespace()
        self.assertIs(views._dated(posts), posts)


if __name__ == '__main__':
    unittest.main()
