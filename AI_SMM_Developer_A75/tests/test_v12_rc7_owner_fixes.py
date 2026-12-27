"""1.2-rc7: fixes from the owner run of 1.2-rc6 (27.12.2026)."""
import json
import types
import unittest
import unittest.mock


class AuthorRootRepair(unittest.TestCase):
    """Claude wrote a 10 589-character content plan whose top-level fields differed: the launch stopped."""

    def test_extra_fields_dropped_text_kept_exactly(self):
        from agent_runtime import repair_author_root
        text = 'Контент-план\n| День | Тема |\n|---|---|\n| Пн | «Доставка» |'
        raw = json.dumps({'answer': text, 'content_contract': {'mode': 'factual'}, 'title': 'x', 'notes': []},
                         ensure_ascii=False)
        self.assertEqual(repair_author_root(raw), {'answer': text, 'content_contract': {'mode': 'factual'}})

    def test_missing_or_bad_contract_becomes_strict_factual(self):
        from agent_runtime import repair_author_root
        self.assertEqual(repair_author_root('{"answer": "Текст"}'), {'answer': 'Текст', 'content_contract': None})
        bad = '{"answer": "Текст", "content_contract": {"mode": "creative"}}'
        self.assertEqual(repair_author_root(bad)['content_contract'], None)

    def test_wrapped_and_fenced_answer(self):
        from agent_runtime import repair_author_root
        raw = '```json\n{"result": {"answer": "Текст", "content_contract": null}}\n```'
        self.assertEqual(repair_author_root(raw), {'answer': 'Текст', 'content_contract': None})

    def test_no_text_is_not_repaired(self):
        from agent_runtime import repair_author_root
        for raw in ('', 'не json', '[]', '{"answer": ""}', '{"text": "Текст"}', '{"answer": 5}'):
            self.assertIsNone(repair_author_root(raw), raw)

    def test_write_requested_artifact_uses_the_repair(self):
        import agent_runtime
        from ollama_resilience import StructuredResponseError
        raw = json.dumps({'answer': 'Готовый план', 'content_contract': {'mode': 'factual'}, 'lead': 'x'},
                         ensure_ascii=False)
        events = []

        def broken(*_a, **_kw):
            raise StructuredResponseError('создание порученного материала',
                                          'Корневой результат не соответствует контракту', raw)
        with unittest.mock.patch.object(agent_runtime, 'request_chat', broken):
            plan = agent_runtime.write_requested_artifact('Сделай контент-план', {}, 'm',
                                                          report=lambda *a, **k: events.append(a[0]))
        self.assertEqual(plan['answer'], 'Готовый план')
        self.assertIn('author_root_repaired', events)

    def test_unrepairable_answer_still_fails(self):
        import agent_runtime
        from ollama_resilience import StructuredResponseError

        def broken(*_a, **_kw):
            raise StructuredResponseError('создание порученного материала',
                                          'Корневой результат не соответствует контракту', '{"x": 1}')
        with unittest.mock.patch.object(agent_runtime, 'request_chat', broken):
            with self.assertRaises(StructuredResponseError):
                agent_runtime.write_requested_artifact('Сделай план', {}, 'm')


class RootErrorNamesFields(unittest.TestCase):
    def test_field_names_only(self):
        from ollama_resilience import StructuredResponseError, _validate_response_root
        schema = {'type': 'object', 'required': ['answer', 'content_contract'], 'additionalProperties': False,
                  'properties': {'answer': {}, 'content_contract': {}}}
        with self.assertRaises(StructuredResponseError) as cm:
            _validate_response_root({'answer': 'секретный текст', 'title': 'Т'}, schema, 'этап')
        msg = str(cm.exception)
        self.assertIn('нет полей: content_contract', msg)
        self.assertIn('лишние поля: title', msg)
        self.assertNotIn('секретный', msg)

    def test_launch_retries_this_error(self):
        from project_launch import is_malformed_answer
        self.assertTrue(is_malformed_answer('создание порученного материала: Корневой результат не '
                                            'соответствует контракту (лишние поля: title)'))


class SingleTaskIsNotADocument(unittest.TestCase):
    """«Добавь задачу снять сторис…» was planned as a new tasks document: paid rewrite, task not added."""

    def test_recognition(self):
        from task_extraction import is_single_task_request as single
        self.assertTrue(single('Добавь задачу снять сторис про доставку в субботу'))
        self.assertTrue(single('Добавь в задачи: снять рилс про витамины'))
        for text in ('Составь задачи на съёмки с раскадровкой', 'Сделай документ задач на неделю',
                     'Добавь задачи на съёмки в документ', 'Расскажи про задачи'):
            self.assertFalse(single(text), text)

    def run_gate(self, utterance, op, kind):
        import sqlite3
        import assistant_controller as ac
        import assistant_ui
        from assistant_tasks import list_tasks
        db = sqlite3.connect(':memory:')
        settled = []
        studio = types.SimpleNamespace(db=db, append_chat=lambda *_a: None)
        controller = ac.AssistantController(studio)
        controller.sync_tasks_document = lambda _pid: None
        controller._settle = lambda plan, reply, status: settled.append((reply, status))
        controller._parent = lambda: None
        shown = []

        class Dialog:
            def __init__(self, card, **kw):
                self.card, self.choice = card, assistant_ui.RUN
                shown.append(kw.get('executes'))

            def exec(self):
                return 0

            def selected_requirements(self):
                return []

            def selected_tasks(self):
                return list(self.card['tasks'])
        plan = types.SimpleNamespace(action={'operation': op, 'artifact_kind': kind}, utterance=utterance,
                                     project_id='p1', turn_id='t1')
        with unittest.mock.patch.object(assistant_ui, 'TaskCardDialog', Dialog):
            go_on = controller.card_gate(plan, None, {'cloud': True, 'author': 'anthropic/x'})
        return go_on, settled, [t['title'] for t in list_tasks(db, 'p1')], shown

    def test_add_task_saved_without_writing_a_document(self):
        go_on, settled, titles, shown = self.run_gate('Добавь задачу снять сторис про доставку в субботу',
                                                      'create_text', 'tasks')
        self.assertFalse(go_on)                       # no cloud document is written
        self.assertEqual(titles, ['Снять сторис про доставку в субботу'])
        self.assertEqual(shown, [False])              # the card offers to save, not to run a paid task
        self.assertEqual(settled[0][1], 'saved_to_tasks')

    def test_tasks_document_request_still_runs(self):
        go_on, settled, titles, _shown = self.run_gate('Составь задачи на съёмки с раскадровкой',
                                                       'create_text', 'tasks')
        self.assertEqual((settled, titles), ([], []))

    def test_other_documents_untouched(self):
        go_on, settled, titles, _ = self.run_gate('Добавь задачу снять сторис', 'create_text', 'calendar')
        self.assertEqual(titles, [])


class OnlyOption(unittest.TestCase):
    def test_only_runs_chosen_steps_and_reaches_sessions(self):
        import owner_self_test as ost
        calls = []
        fake = types.SimpleNamespace(args=types.SimpleNamespace(only={'launch'}), state={'ok': {}})
        self.assertIsNone(ost.Session.step(fake, 'video', lambda shots: calls.append(1)))
        self.assertEqual(calls, [])
        args = types.SimpleNamespace(home='/h', skip_local=False, chat_models=False, chat_models_only=False,
                                     only={'launch', 'strategy'})
        cmd = ost._session_cmd(args, '/r', 1)
        self.assertEqual(cmd[-2:], ['--only', 'launch,strategy'])


if __name__ == '__main__':
    unittest.main()
