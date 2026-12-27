"""1.2-rc5: fixes from the owner's 1.2-rc3 self-test.

* «сделай 9:16» went to the paid Kie video edit instead of the local crop, and «первые 3 секунды
  … в стиле акварели» lost its 3-second range;
* the shooting tasks of «Запуск проекта» were written without the content plan.
"""
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generic_text_review as G  # noqa: E402
import media_commands as M  # noqa: E402
import project_launch as L  # noqa: E402


def steps(text, raw):
    return [(s.tool, s.aspect, s.start, s.end) for s in M.plan_for(text, 'video', raw).steps]


class VideoPlanFollowsTheOwnersWords(unittest.TestCase):
    def test_aspect_ratio_is_a_free_local_crop(self):
        raw = [{'tool': 'video_trim', 'start': 1}, {'tool': 'video_generative', 'prompt': 'Изменить соотношение сторон на 9:16'},
               {'tool': 'video_subtitles'}]
        got = steps('Сделай это видео 9:16, обрежь первую секунду и добавь субтитры', raw)
        self.assertEqual(got, [('video_trim', '', 1.0, None), ('video_crop', '9:16', None, None),
                               ('video_subtitles', '', None, None)])

    def test_first_seconds_become_the_edited_range(self):
        raw = [{'tool': 'video_generative', 'prompt': 'первые 3 секунды в стиле акварели', 'start': 0}]
        self.assertEqual(steps('Сделай первые 3 секунды этого видео в стиле акварельного рисунка', raw),
                         [('video_generative', '', 0.0, 3.0)])
        self.assertEqual([(s.start, s.end) for s in M.fallback_video_plan('Первую секунду в стиле аниме').steps],
                         [(0.0, 1.0)])

    def test_mixed_request_keeps_only_the_wanted_paid_step(self):
        raw = [{'tool': 'video_generative', 'prompt': 'в стиле аниме'}, {'tool': 'video_generative', 'prompt': 'сделать вертикальным'}]
        self.assertEqual(steps('Сделай вертикальным и в стиле аниме', raw),
                         [('video_generative', '', None, None), ('video_crop', '9:16', None, None)])

    def test_colour_wish_is_local(self):
        got = M.plan_for('Сделай видео ярче', 'video', [{'tool': 'video_generative', 'prompt': 'сделать ярче'}]).steps
        self.assertEqual([s.tool for s in got], ['video_color'])
        self.assertGreater(got[0].brightness, 0)

    def test_real_object_edit_stays_paid(self):
        self.assertEqual(steps('Убери коробку с 5-й по 12-ю секунду', [{'tool': 'video_generative', 'prompt': 'убрать коробку'}]),
                         [('video_generative', '', 5.0, 12.0)])


def db_with_documents():
    db = sqlite3.connect(':memory:')
    db.execute("CREATE TABLE manager_documents (id TEXT, project_id TEXT, kind TEXT, title TEXT, content TEXT, "
               "created_at TEXT, updated_at TEXT)")
    rows = [('s', 'p', 'strategy', 'Стратегия', 'Цели и рубрики', '1', '1'),
            ('c1', 'p', 'calendar', 'Старый план', 'старый', '1', '1'),
            ('c2', 'p', 'calendar', 'Контент-план', '| День | Формат |\n|---|---|\n| День 1 | Reels |', '2', '2'),
            ('t', 'p', 'tasks', L.TASKS_DOCUMENT_TITLE, 'служебный', '3', '3'),
            ('x', 'other', 'calendar', 'Чужой', 'чужой', '9', '9')]
    db.executemany('INSERT INTO manager_documents VALUES (?,?,?,?,?,?,?)', rows)
    return db


class LaunchStepsBuildOnEarlierDocuments(unittest.TestCase):
    def test_tasks_step_gets_the_latest_content_plan(self):
        request = L.build_steps(('tasks',), 'упор на доставку')[0].message
        basis = L.launch_basis(db_with_documents(), 'p', request)
        self.assertEqual([b['document_id'] for b in basis], ['c2'])
        self.assertIn('День 1', basis[0]['content'])
        self.assertEqual(basis[0]['authority'], 'derived_project_document_not_factual_evidence')

    def test_plan_step_gets_the_strategy_and_other_requests_nothing(self):
        db = db_with_documents()
        self.assertEqual([b['kind'] for b in L.launch_basis(db, 'p', L.STEPS[1][3])], ['strategy'])
        self.assertEqual(L.launch_basis(db, 'p', L.STEPS[0][3]), [])
        self.assertEqual(L.launch_basis(db, 'p', 'Напиши пост про витамины'), [])

    def test_compile_execution_adds_the_basis(self):
        source = (HERE / 'dialogue_execution.py').read_text(encoding='utf-8')
        self.assertIn("context['existing_documents'].extend(launch_basis(db,plan.project_id,request))", source)

    def test_reviewers_see_the_basis(self):
        seen = []

        def fake(body, **kwargs):
            seen.append(json.loads(body['messages'][1]['content']))
            return {'message': {'content': json.dumps({'pass': True, 'issues': []})}}

        context = {'existing_documents': [{'kind': 'calendar', 'title': 'Контент-план', 'content': '| День 1 | Reels |',
                                           'authority': 'derived_project_document_not_factual_evidence'},
                                          {'kind': 'dialogue_context', 'title': 'm', 'content': 'реплика',
                                           'authority': 'derived_dialogue_context_not_factual_evidence'}]}
        with mock.patch.object(G, 'request_chat', side_effect=fake):
            try:
                G.review_dimension('Составь задачи на съёмки к постам контент-плана', 'Задача 1', context,
                                   'requirements', 'reviewer')
            except Exception:
                pass
            try:
                G.review_dimension('Составь задачи', 'Задача 1', context, 'format_and_tone', 'reviewer')
            except Exception:
                pass
        self.assertTrue(seen)
        self.assertEqual([d['title'] for d in seen[0]['basis_documents']], ['Контент-план'])
        if len(seen) > 1:
            self.assertEqual(seen[-1]['basis_documents'], [])


if __name__ == '__main__':
    unittest.main()


class ChatModelStaysLoaded(unittest.TestCase):
    """Owner run 1.2-rc5: the first chat-model call timed out on a cold load and stopped the launch."""

    def test_launch_step_needs_no_chat_model(self):
        import dataclasses
        import dialogue_runtime as D

        @dataclasses.dataclass
        class P:
            action: dict
            normalizations: tuple = ()

        class Contract:
            def available_operations(self):
                return ['respond', 'clarify', 'create_text']

            def validate(self, value):
                return P(value)

        message = L.build_steps(('calendar',), 'упор на доставку')[0].message
        plan = D.launch_step_plan(Contract(), message)
        self.assertEqual((plan.action['operation'], plan.action['artifact_kind']), ('create_text', 'calendar'))
        self.assertEqual(plan.normalizations[-1]['basis'], 'project_launch_step')
        self.assertIsNone(D.launch_step_plan(Contract(), 'Сделай контент-план на неделю'))

    def test_understand_dialogue_skips_the_model_for_a_launch_step(self):
        import dialogue_runtime as D
        sentinel = object()
        with mock.patch.object(D, 'launch_step_plan', return_value=sentinel), \
                mock.patch.object(D, 'DialogueContract'), \
                mock.patch('central_dialogue_transport.request_central_dialogue') as call:
            self.assertIs(D.understand_dialogue('шаг', {}, model='m'), sentinel)
        call.assert_not_called()

    def test_same_settings_and_keep_alive(self):
        import local_chat as C
        payload = C.local_payload({'model': 'm', 'options': {'temperature': 0}})
        self.assertEqual(payload['options'], {'temperature': 0, 'num_ctx': C.CHAT_NUM_CTX})
        self.assertEqual(payload['keep_alive'], C.CHAT_KEEP_ALIVE)
        source = (HERE / 'dialogue_runtime.py').read_text(encoding='utf-8')
        self.assertIn("'num_ctx':CHAT_NUM_CTX", source)

    def test_extraction_uses_the_chat_settings(self):
        import task_extraction as T
        seen = {}

        def fake(payload, **kwargs):
            seen.update(payload=payload, timeout=kwargs.get('timeout'))
            return {'message': {'content': '{"tasks": [], "requirements": []}'}}

        with mock.patch('ollama_resilience.request_chat', side_effect=fake), \
                mock.patch('local_chat.is_loaded', return_value=True):
            T.extract_task_card('привет', {}, model='hf.co/google/gemma')
        import local_chat as C
        self.assertEqual(seen['payload']['options']['num_ctx'], C.CHAT_NUM_CTX)
        self.assertEqual(seen['payload']['keep_alive'], C.CHAT_KEEP_ALIVE)
        self.assertEqual(seen['timeout'], 120)

    def test_cold_model_gets_more_time(self):
        import local_chat as C
        with mock.patch.object(C, 'is_loaded', return_value=False):
            self.assertEqual(C.call_timeout('m', 180), 180 + C.COLD_EXTRA_TIMEOUT)
        with mock.patch.object(C, 'is_loaded', return_value=True):
            self.assertEqual(C.call_timeout('m', 180), 180)

    def test_warm_up_never_runs_in_tests_or_for_cloud(self):
        import local_chat as C
        with mock.patch.dict('os.environ', {'QT_QPA_PLATFORM': 'offscreen'}):
            self.assertIsNone(C.warm_up_in_background('m'))
        self.assertFalse(C.warm_up('anthropic/claude'))
        source = (HERE / 'app.py').read_text(encoding='utf-8')
        self.assertIn('warm_up_in_background()', source)
