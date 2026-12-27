"""Q34: the chat runs on a local model; the comparison of local chat models."""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import assistant_cloud as ac  # noqa: E402
import chat_benchmark as cb  # noqa: E402
import local_chat as lc  # noqa: E402
import ollama_resilience as orz  # noqa: E402


class ChatModelSetting(unittest.TestCase):
    def test_default_saved_and_env(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lc, '_installed_names', return_value=None):
            self.assertEqual(lc.chat_model({}, root=tmp), lc.DEFAULT_MODEL)
            lc.set_chat_model('gpt-oss:20b', root=tmp)
            self.assertEqual(lc.chat_model({}, root=tmp), 'gpt-oss:20b')
            self.assertEqual(lc.chat_model({'AI_SMM_LOCAL_DIALOGUE_MODEL': 'gemma3:4b'}, root=tmp), 'gemma3:4b')

    def test_cloud_models_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('anthropic/claude-haiku-5-5', 'openai/gpt-5', 'kie/gpt-6-2-sol', ''):
                with self.assertRaises(ValueError):
                    lc.set_chat_model(name, root=tmp)
            with self.assertRaises(ValueError):
                lc.chat_model({'AI_SMM_LOCAL_DIALOGUE_MODEL': 'anthropic/claude-sonnet-5-5'}, root=tmp)
            Path(tmp, lc.SETTINGS_FILE).write_text('{"model": "openai/gpt-5"}', encoding='utf-8')
            with mock.patch.object(lc, '_installed_names', return_value=None):
                self.assertEqual(lc.chat_model({}, root=tmp), lc.DEFAULT_MODEL)

    def test_candidates_are_local_and_fit_the_ram(self):
        self.assertEqual(lc.CANDIDATES[0]['model'], lc.DEFAULT_MODEL)
        self.assertIn('gemma-4-E4B', lc.DEFAULT_MODEL)
        for cand in lc.CANDIDATES:
            self.assertTrue(lc._is_local(cand['model']))
            self.assertLess(cand['size_gb'], 20)


class ChatStaysLocalWithCloudConsent(unittest.TestCase):
    def test_central_and_task_extractor_are_local_documents_go_to_claude(self):
        db = sqlite3.connect(':memory:')
        ac.set_cloud_consent(db, 'p1', True)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {'AI_SMM_TEST_ROOT': tmp}, clear=False), \
                mock.patch.object(ac, 'anthropic_key_present', return_value=True), \
                mock.patch('claude_route.claude_route', return_value='kie'), \
                mock.patch.object(ac, 'review_pool', return_value=ac.KIE_REVIEW_POOL), \
                mock.patch.object(ac, 'light_model', return_value='kie/x'):
            os.environ.pop('AI_SMM_LOCAL_DIALOGUE_MODEL', None)
            lc.set_chat_model('hf.co/google/gemma-4-E4B-it-qat-q4_0-gguf', root=tmp)
            models = ac.assistant_models(db, 'p1', environ={})
        self.assertTrue(models['cloud'])
        self.assertEqual(models['central'], 'hf.co/google/gemma-4-E4B-it-qat-q4_0-gguf')
        self.assertEqual(models['task_extractor'], models['central'])
        self.assertEqual(models['author'], ac.AUTHOR_MODEL)

    def test_transport_sends_a_local_central_model_to_ollama_only(self):
        import central_dialogue_transport as cdt
        calls = []
        with mock.patch('ollama_resilience.request_chat', side_effect=lambda p, **k: calls.append(p) or {'message': {}}), \
                mock.patch('text_providers.call_text', side_effect=AssertionError('cloud must not be called')):
            cdt.request_central_dialogue({'model': 'gpt-oss:20b', 'messages': [{'role': 'user', 'content': '{}'}]},
                                         stage='t')
        self.assertEqual(calls[0]['model'], 'gpt-oss:20b')


class ThinkSwitchRetry(unittest.TestCase):
    def test_model_without_think_switch_is_asked_again_without_it(self):
        seen = []

        def fake(payload, **kw):
            seen.append(dict(payload))
            if 'think' in payload:
                raise RuntimeError('"gpt-oss:20b" does not support thinking')
            return {'message': {'content': '{}'}}
        with mock.patch.object(orz, '_request_chat', side_effect=fake):
            orz.request_chat({'model': 'gpt-oss:20b', 'think': False, 'messages': []}, stage='t')
        self.assertEqual(len(seen), 2)
        self.assertNotIn('think', seen[1])

    def test_other_errors_are_not_retried(self):
        with mock.patch.object(orz, '_request_chat', side_effect=RuntimeError('connection refused')) as call:
            with self.assertRaises(RuntimeError):
                orz.request_chat({'model': 'm', 'think': False, 'messages': []}, stage='t')
        self.assertEqual(call.call_count, 1)


class Benchmark(unittest.TestCase):
    def fake_understand(self, answers):
        def understand(text, snapshot, *, model):
            op = answers.get(text, 'respond')
            if op == 'boom':
                raise ValueError('AI не дал допустимый план')
            return SimpleNamespace(action={'operation': op})
        return understand

    def test_cases_cover_every_route_and_clarify(self):
        expected = set().union(*(c['expect'] for c in cb.CASES))
        for op in ('respond', 'clarify', 'create_text', 'open_document', 'rename_document', 'revise_saved',
                   'project_control', 'research', 'video_edit', 'image_edit'):
            self.assertIn(op, expected)
        self.assertGreaterEqual(sum(1 for c in cb.CASES if c.get('tasks')), 3)
        self.assertGreaterEqual(sum(1 for c in cb.CASES if c.get('rules')), 2)
        self.assertGreaterEqual(sum(1 for c in cb.CASES if c['expect'] == {'clarify'}), 1)

    def test_scores_right_and_wrong_decisions(self):
        perfect = {c['text']: sorted(c['expect'])[0] for c in cb.CASES}
        perfect['Сделай что-нибудь с этим'] = 'clarify'
        wrong = dict(perfect, **{'Открой стратегию': 'create_text', 'Сделай что-нибудь с этим': 'create_text',
                                 'Привет! Как настроение?': 'boom'})

        def extract(text, project, *, model):
            case = next(c for c in cb.CASES if c['text'] == text)
            return {'tasks': [{'title': 'снять'}] if case.get('tasks') else [],
                    'requirements': ['правило'] if case.get('rules') else []}
        with mock.patch.object(cb, 'vram_mb', return_value=(5000, 6000)):
            good = cb.run_model('a', lambda case: {}, {}, understand=self.fake_understand(perfect), extract=extract)
            bad = cb.run_model('b', lambda case: {}, {}, understand=self.fake_understand(wrong),
                               extract=lambda *a, **k: {'tasks': [], 'requirements': []})
        self.assertEqual(good['actions_ok'], len(cb.CASES))
        self.assertEqual(good['extract_ok'], good['extract_total'])
        self.assertEqual(good['vram_mb'], 5000)
        self.assertEqual(bad['actions_ok'], len(cb.CASES) - 3)
        self.assertEqual(bad['errors'], 1)
        self.assertLess(bad['clarify_ok'], good['clarify_ok'])
        self.assertLess(bad['extract_ok'], bad['extract_total'])
        self.assertEqual([r['model'] for r in cb.ranked([bad, good])], ['a', 'b'])

    def test_is_installed_matches_latest_tag(self):
        self.assertTrue(cb.is_installed('gpt-oss:20b', {'gpt-oss:20b'}))
        self.assertTrue(cb.is_installed('hf.co/google/gemma-4-E4B-it-qat-q4_0-gguf',
                                        {'hf.co/google/gemma-4-E4B-it-qat-q4_0-gguf:latest'}))
        self.assertFalse(cb.is_installed('gpt-oss:20b', set()))


class SelfTestWiring(unittest.TestCase):
    def test_flags_and_only_mode(self):
        import owner_self_test as ost
        args = ost.parse(['--chat-models-only'])
        self.assertTrue(args.chat_models_only)
        self.assertIn('--chat-models-only', ost._session_cmd(args, Path('.'), 1))
        self.assertIn('chat_models', ost.TITLES)
        rows = {'chat_models': {'status': 'pass'}}
        self.assertTrue(ost.summary(rows, ['chat_models'])['ready'])
        self.assertFalse(ost.summary(rows)['ready'])

    def test_launcher_runs_only_the_comparison(self):
        text = (HERE.parent.parent / 'AI_SMM_Work_Architecture_A75' / 'RUN_CHAT_MODEL_TEST.cmd').read_bytes()
        self.assertIn(b'owner_self_test.py --chat-models-only', text)
        self.assertIn(b'\r\n', text)


class ChatModelPicker(unittest.TestCase):
    def test_picker_saves_an_installed_model_and_refuses_a_missing_one(self):
        from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
        QApplication.instance() or QApplication([])
        import ai_mode_panel
        said = []
        studio = SimpleNamespace(db=sqlite3.connect(':memory:'), current_project=None,
                                 append_chat=lambda who, text: said.append(text), show_api_keys=lambda: None)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'AI_SMM_TEST_ROOT': tmp}):
            os.environ.pop('AI_SMM_LOCAL_DIALOGUE_MODEL', None)
            button = ai_mode_panel.make_button(studio)
            gemma = lc.CANDIDATES[1]  # Qwen3 8B since 1.2-rc3: a non-default installed model
            with mock.patch.object(cb, 'installed', return_value={'qwen3:8b', lc.DEFAULT_MODEL + ':latest'}), \
                    mock.patch.object(QInputDialog, 'getItem',
                                      side_effect=lambda *a, **k: (a[3][1], True)):
                button.choose_chat_model()
            self.assertEqual(lc.chat_model(), gemma['model'])
            self.assertIn(gemma['model'], said[-1])
            with mock.patch.object(cb, 'installed', return_value={'qwen3:8b'}), \
                    mock.patch.object(QInputDialog, 'getItem', side_effect=lambda *a, **k: (a[3][3], True)), \
                    mock.patch.object(QMessageBox, 'information') as info:
                button.choose_chat_model()
            self.assertEqual(lc.chat_model(), gemma['model'])
            self.assertIn('ollama pull', info.call_args[0][2])


class MisconfiguredChatModel(unittest.TestCase):
    def test_cloud_name_in_env_keeps_the_app_working_and_local(self):
        import central_dialogue_transport as cdt
        db = sqlite3.connect(':memory:')
        ac.set_cloud_consent(db, 'p1', True)
        env = {'AI_SMM_LOCAL_DIALOGUE_MODEL': 'openai/gpt-5'}
        lc._INSTALLED_CACHE.update(names={'qwen3:8b'}, at=__import__('time').monotonic())
        self.assertEqual(cdt.default_central_model(env), 'qwen3:8b')
        with mock.patch.object(ac, 'anthropic_key_present', return_value=True), \
                mock.patch('claude_route.claude_route', return_value='kie'), \
                mock.patch.object(ac, 'review_pool', return_value=ac.KIE_REVIEW_POOL), \
                mock.patch.object(ac, 'light_model', return_value='kie/x'):
            self.assertEqual(ac.assistant_models(db, 'p1', environ=env)['central'], 'qwen3:8b')


if __name__ == '__main__':
    unittest.main()
