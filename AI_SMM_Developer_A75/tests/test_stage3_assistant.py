"""Stage 3: cloud consent, Claude coordinator, task card, project rules, research."""
import json
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

import assistant_cloud as ac
import assistant_controller as actl
import assistant_research as ar
import assistant_tasks as at
import central_dialogue_transport as cdt
import cloud_credentials as cc
import project_rules as pr
import task_extraction as te
import usage_ledger as ul
from dialogue_runtime import DialogueContract, OPERATIONS



def setUpModule():
    # 26.12.2026: direct Anthropic/OpenAI are a reserve the owner allows per session.
    # These tests exercise those transports, so the reserve is allowed here.
    import direct_fallback
    direct_fallback.allow(True)


def tearDownModule():
    import direct_fallback
    direct_fallback.allow(False)

def snapshot(caps=None):
    return {'schema_version': 1, 'project_id': 'p1', 'current_message_id': 'message:1',
            'project': {'name': 'Аптека', 'category': 'Аптека', 'description': 'Сеть аптек'},
            'documents': {}, 'messages': {'message:1': {'id': 'message:1', 'role': 'user',
                                                        'content': 'Как вести аптеку?', 'created_at': 't'}},
            'sources': {'current': None}, 'selected_id': None,
            'ui_context': {'capabilities': caps or {}}}


class ConsentAndModelsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        cc.clear_api_key('anthropic')

    tearDown = setUp

    def test_no_key_means_local_and_no_question(self):
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': ''}):
            self.assertFalse(ac.consent_needed(self.db, 'p1'))
            models = ac.assistant_models(self.db, 'p1')
        self.assertFalse(models['cloud'])
        self.assertEqual(models['reason'], 'no_anthropic_key')
        self.assertEqual(models['author'], 'qwen3:8b')

    def test_key_asks_once_and_respects_decision(self):
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'k'}):
            self.assertTrue(ac.consent_needed(self.db, 'p1'))
            self.assertFalse(ac.assistant_models(self.db, 'p1')['cloud'])
            ac.set_cloud_consent(self.db, 'p1', False)
            self.assertFalse(ac.consent_needed(self.db, 'p1'))
            self.assertEqual(ac.assistant_models(self.db, 'p1')['reason'], 'cloud_denied')
            ac.set_cloud_consent(self.db, 'p1', True)
            models = ac.assistant_models(self.db, 'p1')
            self.assertTrue(models['cloud'])
            # Q34 (26.12.2026): the chat stays local; Claude writes documents.
            self.assertFalse(models['central'].startswith(('anthropic/', 'openai/')))
            self.assertEqual(models['author'], 'anthropic/claude-sonnet-5-5')
            self.assertEqual(models['reviewer'], 'anthropic/claude-haiku-5-5')
            # Consent is per project.
            self.assertTrue(ac.consent_needed(self.db, 'p2'))


class CentralCoordinatorTests(unittest.TestCase):
    def test_claude_is_cloud_coordinator_and_gets_schema(self):
        seen = {}

        def fake(model, messages, **kw):
            seen['model'], seen['messages'], seen['kw'] = model, messages, kw
            return {'message': {'content': '{}'}}
        with mock.patch('text_providers.call_text', side_effect=fake):
            cdt.request_central_dialogue({'model': 'anthropic/claude-sonnet-5-5', 'format': {'type': 'object'},
                                          'messages': [{'role': 'user', 'content': '{}'}]}, stage='d')
        self.assertEqual(seen['model'], 'anthropic/claude-sonnet-5-5')
        self.assertEqual(seen['kw']['response_format'], 'json_object')
        self.assertIn('JSON-схема', seen['messages'][-1]['content'])

    def test_claude_failure_falls_back_to_local(self):
        with mock.patch('text_providers.call_text', side_effect=RuntimeError('нет сети')), \
             mock.patch('ollama_resilience.request_chat', return_value={'message': {'content': '{}'}}) as local:
            cdt.request_central_dialogue({'model': 'anthropic/claude-sonnet-5-5', 'messages': []}, stage='d')
        self.assertEqual(local.call_args.args[0]['model'], 'qwen3:8b')

    def test_research_operation_only_with_cloud_capability(self):
        self.assertIn('research', OPERATIONS)
        self.assertNotIn('research', DialogueContract('Как вести аптеку?', snapshot()).available_operations())
        self.assertIn('research', DialogueContract('Как вести аптеку?',
                                                   snapshot({'web_research': True})).available_operations())

    def test_claude_json_reply_fence_is_removed(self):
        import text_providers as tp
        response = SimpleNamespace(stop_reason='end_turn', model='claude-sonnet-5-5', stop_details=None,
                                   content=[SimpleNamespace(type='text', text='```json\n{"a": 1}\n```')],
                                   usage=SimpleNamespace(input_tokens=1, output_tokens=1))
        client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=lambda **k: response)))
        with mock.patch.object(tp, '_make_anthropic_client', return_value=client):
            out = tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}],
                               response_format='json_object', environ={'ANTHROPIC_API_KEY': 'k'})
        self.assertEqual(json.loads(out['message']['content']), {'a': 1})


class ExtractionTests(unittest.TestCase):
    def reply(self, obj):
        return {'message': {'content': json.dumps(obj, ensure_ascii=False)}}

    def test_cloud_extraction_validates_and_filters_known_rules(self):
        raw = {'tasks': [{'title': 'Серия постов к Новому году', 'section': 'calendar', 'details': 'витамины'},
                         {'title': 'Фото с ёлкой в фирменных цветах', 'section': 'media'},
                         {'title': '', 'section': 'x'}, 'мусор'],
               'requirements': ['Без медицинских обещаний', 'без медицинских обещаний', 'Тон дружелюбный']}
        with mock.patch('text_providers.call_text', return_value=self.reply(raw)) as call:
            card = te.extract_task_card('…', {'name': 'Аптека'}, model='anthropic/claude-haiku-5-5',
                                        rules=['Тон дружелюбный'])
        self.assertEqual([t['section'] for t in card['tasks']], ['calendar', 'media'])
        self.assertEqual(card['requirements'], ['Без медицинских обещаний'])
        self.assertEqual(call.call_args.kwargs['response_format'], 'json_object')

    def test_local_extraction_uses_ollama(self):
        with mock.patch('ollama_resilience.request_chat',
                        return_value={'message': {'content': 'Ответ: {"tasks": [], "requirements": []}'}}) as chat:
            card = te.extract_task_card('Привет', {}, model='qwen3:8b')
        self.assertEqual(card['tasks'], [])
        self.assertEqual(chat.call_args.args[0]['format'], 'json')

    def test_bad_reply_is_an_error(self):
        with mock.patch('text_providers.call_text', return_value={'message': {'content': 'нет'}}):
            with self.assertRaises(te.ExtractionError):
                te.extract_task_card('x', {}, model='anthropic/claude-haiku-5-5')

    def test_card_rules(self):
        self.assertTrue(te.card_needs_confirmation({'tasks': [], 'requirements': []}, 'create_text'))
        self.assertFalse(te.card_needs_confirmation({'tasks': [{'title': 'a'}], 'requirements': []}, 'respond'))
        self.assertTrue(te.card_needs_confirmation({'tasks': [], 'requirements': ['r']}, 'respond'))
        self.assertTrue(te.card_needs_confirmation({'tasks': [{}, {}], 'requirements': []}, 'image_edit'))

    def test_worker_extraction_policy_and_failure_is_not_fatal(self):
        plan = SimpleNamespace(action={'operation': 'respond'})
        self.assertIsNone(actl.run_extraction('x', snapshot(), plan, {'cloud': False, 'extractor': 'qwen3:8b'}))
        plan = SimpleNamespace(action={'operation': 'resume'})
        self.assertIsNone(actl.run_extraction('x', snapshot(), plan, {'cloud': True, 'extractor': 'm'}))
        plan = SimpleNamespace(action={'operation': 'create_text'})
        with mock.patch('task_extraction.extract_task_card', side_effect=RuntimeError('boom')):
            card = actl.run_extraction('x', snapshot(), plan, {'cloud': False, 'extractor': 'qwen3:8b'})
        self.assertEqual(card['tasks'], [])
        self.assertIn('boom', card['error'])


class RulesAndTasksTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')

    def test_rules_dedupe_and_feed_generation(self):
        self.assertIsNone(pr.rules_material(self.db, 'p1'))
        added = pr.add_rules(self.db, 'p1', ['Без медицинских обещаний', '  без   медицинских обещаний ', ''])
        self.assertEqual(added, ['Без медицинских обещаний'])
        material = pr.rules_material(self.db, 'p1')
        self.assertTrue(material['verified'])
        self.assertIn('медицинских', material['content'])
        rule = pr.list_rules(self.db, 'p1')[0]
        pr.deactivate_rule(self.db, 'p1', rule['id'])
        self.assertIsNone(pr.rules_material(self.db, 'p1'))
        self.assertEqual(pr.list_rules(self.db, 'p2'), [])

    def test_compile_execution_passes_rules_as_verified_material(self):
        pr.add_rules(self.db, 'p1', ['Пиши без эмодзи'])
        from dialogue_execution import project_rules_material
        self.assertIn('эмодзи', project_rules_material(self.db, 'p1')['content'])

    def test_tasks_queue_and_document(self):
        saved = at.add_tasks(self.db, 'p1', [{'title': 'Серия постов', 'section': 'calendar', 'details': '5 шт'},
                                             {'title': 'Раскадровка', 'section': 'weird'}, {'title': ''}])
        self.assertEqual([t['section'] for t in saved], ['calendar', 'other'])
        doc = at.render_document(at.list_tasks(self.db, 'p1'))
        self.assertIn('Серия постов', doc)
        self.assertIn('Контент-план', doc)
        at.set_status(self.db, 'p1', saved[0]['id'], 'done')
        self.assertEqual(len(at.list_tasks(self.db, 'p1')), 1)
        with self.assertRaises(ValueError):
            at.set_status(self.db, 'p1', saved[0]['id'], 'bogus')

    def test_sync_document_creates_then_updates(self):
        self.db.execute('CREATE TABLE manager_documents(id TEXT, project_id TEXT, kind TEXT, title TEXT)')
        calls = []

        class Core:
            def create_document(self, exporter, **kw):
                calls.append(('create', kw))
                outer.db.execute('INSERT INTO manager_documents VALUES(?,?,?,?)',
                                 (kw['document_id'], kw['project_id'], kw['kind'], kw['title']))

            def save_document(self, exporter, **kw):
                calls.append(('save', kw))
        outer = self
        at.add_tasks(self.db, 'p1', [{'title': 'Пост', 'section': 'calendar'}])
        at.sync_document(Core(), self.db, None, 'p1', 't1')
        at.sync_document(Core(), self.db, None, 'p1', 't2')
        self.assertEqual([c[0] for c in calls], ['create', 'save'])
        self.assertEqual(calls[1][1]['kind'], 'tasks')


def _block(**kw):
    return SimpleNamespace(**kw)


class ResearchTests(unittest.TestCase):
    def setUp(self):
        ul.reset_memory_for_tests()

    def test_research_resumes_pause_and_collects_sources(self):
        first = SimpleNamespace(stop_reason='pause_turn', container=SimpleNamespace(id='c1'),
                                content=[_block(type='server_tool_use', name='web_search'),
                                         _block(type='web_search_tool_result',
                                                content=[_block(url='https://a.ru', title='A')])],
                                usage=SimpleNamespace(input_tokens=1000, output_tokens=0,
                                                      server_tool_use=SimpleNamespace(web_search_requests=2)))
        second = SimpleNamespace(stop_reason='end_turn', container=None,
                                 content=[_block(type='text', text='Советы: …',
                                                 citations=[_block(url='https://b.ru', title='B'),
                                                            _block(url='https://a.ru', title='A')])],
                                 usage=SimpleNamespace(input_tokens=2000, output_tokens=500,
                                                       server_tool_use=SimpleNamespace(web_search_requests=1)))
        calls = []

        def create(**kw):
            calls.append(kw)
            return [first, second][len(calls) - 1]
        client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
        with mock.patch.object(ar, '_make_anthropic_client', return_value=client):
            result = ar.research('Как вести аптеку?', {'name': 'Аптека', 'category': 'Аптека'},
                                 rules=['Без медицинских обещаний'], api_key='k')
        self.assertEqual(calls[0]['tools'][0]['type'], 'web_search_20260318')
        self.assertEqual(calls[0]['fallbacks'], 'default')
        self.assertEqual(calls[1]['container'], 'c1')
        self.assertEqual(calls[1]['messages'][-1]['role'], 'assistant')
        self.assertIn('Без медицинских обещаний', calls[0]['messages'][0]['content'])
        self.assertEqual([s['url'] for s in result['sources']], ['https://a.ru', 'https://b.ru'])
        self.assertEqual(result['searches'], 3)
        self.assertGreater(result['cost_usd'], 0.03)
        reply = ar.format_reply(result)
        self.assertIn('https://b.ru', reply)
        self.assertIn('Источники', reply)
        self.assertEqual(ul.entries()[-1]['web_searches'], 3)

    def test_research_without_key_sends_nothing(self):
        with mock.patch('cloud_credentials.get_api_key', return_value=''):
            with self.assertRaises(RuntimeError):
                ar.research('x', {})


class CardGateTests(unittest.TestCase):
    """Qt card flow with a scripted dialog choice."""

    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.db = sqlite3.connect(':memory:')
        self.db.execute('CREATE TABLE manager_documents(id TEXT, project_id TEXT, kind TEXT, title TEXT)')
        self.chat, self.replies = [], []
        db = self.db
        studio = SimpleNamespace(
            db=db, current_project='p1', append_chat=lambda who, text: self.chat.append(text),
            _dialogue_reply=lambda text, complete_turn=False: self.replies.append((text, complete_turn)),
            _record_dialogue_projection=lambda *a, **k: None,
            core=SimpleNamespace(workspace=lambda pid: '/tmp', create_document=lambda *a, **k: None,
                                 save_document=lambda *a, **k: None),
            _export_document_files=None, load_manager_documents=lambda: None,
            ai_status=SimpleNamespace(setText=lambda t: None),
            message=SimpleNamespace(setPlainText=lambda t: self.chat.append('composer:' + t)))
        self.controller = actl.AssistantController(studio)
        self.card = {'tasks': [{'title': 'Серия постов', 'section': 'calendar', 'details': ''},
                               {'title': 'Фото с ёлкой', 'section': 'media', 'details': ''}],
                     'requirements': ['Без медицинских обещаний']}

    def gate(self, choice, op='create_text'):
        plan = SimpleNamespace(action={'operation': op}, project_id='p1', turn_id='t' * 32, utterance='Сделай всё')
        with mock.patch('assistant_ui.TaskCardDialog.exec', lambda dialog: dialog._finish(choice)):
            return self.controller.card_gate(plan, self.card, {'cloud': True, 'author': 'anthropic/claude-sonnet-5-5'})

    def test_run_keeps_plan_saves_rest_and_rules(self):
        self.assertTrue(self.gate('run'))
        self.assertEqual([t['title'] for t in at.list_tasks(self.db, 'p1')], ['Фото с ёлкой'])
        self.assertEqual([r['text'] for r in pr.list_rules(self.db, 'p1')], ['Без медицинских обещаний'])
        self.assertEqual(self.replies, [])

    def test_save_settles_turn_without_running(self):
        self.assertFalse(self.gate('save'))
        self.assertEqual(len(at.list_tasks(self.db, 'p1')), 2)
        self.assertTrue(self.replies[0][1])

    def test_edit_returns_text_and_saves_nothing(self):
        self.assertFalse(self.gate('edit'))
        self.assertEqual(at.list_tasks(self.db, 'p1'), [])
        self.assertEqual(pr.list_rules(self.db, 'p1'), [])
        self.assertIn('composer:Сделай всё', self.chat)

    def test_no_card_or_continuation_passes_through(self):
        plan = SimpleNamespace(action={'operation': 'resume'}, project_id='p1', turn_id='t', utterance='')
        self.assertTrue(self.controller.card_gate(plan, self.card, {}))
        plan = SimpleNamespace(action={'operation': 'create_text'}, project_id='p1', turn_id='t', utterance='')
        self.assertTrue(self.controller.card_gate(plan, None, {}))

    def test_respond_with_requirements_saves_rules_and_continues(self):
        self.card = {'tasks': [], 'requirements': ['Пиши без эмодзи']}
        self.assertTrue(self.gate('run', op='respond'))
        self.assertEqual([r['text'] for r in pr.list_rules(self.db, 'p1')], ['Пиши без эмодзи'])


if __name__ == '__main__':
    unittest.main()
