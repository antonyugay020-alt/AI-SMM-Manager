"""1.2-rc11 (owner self-test rc10): «сделай короткую стратегию … на месяц» is one document, not a bundle.

The local chat model returned create_bundle and the program then asked for a posting schedule.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from dialogue_runtime import DialogueContract, dialogue_snapshot, TOOL_DESCRIPTIONS
from task_extraction import asks_for_bundle, names_one_document, single_document_kind
from test_r86_semantic_dialogue import decision


class Words(unittest.TestCase):
    def test_bundle_only_when_asked(self):
        self.assertFalse(asks_for_bundle('Сделай короткую стратегию продвижения в Instagram для этого проекта на месяц'))
        self.assertFalse(asks_for_bundle('Сделай SMM-стратегию проекта на 3 месяца: цели и KPI, аудитории, рубрики, '
                                         'форматы (Reels, карусели, Истории) и частоту публикаций.'))
        self.assertFalse(asks_for_bundle('🚀 Запуск проекта, шаг 1 из 4: Стратегия на 3 месяца'))
        self.assertTrue(asks_for_bundle('Сделай стратегию и контент-план на месяц'))
        self.assertTrue(asks_for_bundle('Собери комплект: стратегия и календарь'))
        self.assertEqual(single_document_kind('Сделай контент-план на неделю', 'bundle'), 'calendar')
        self.assertEqual(single_document_kind('Сделай короткую стратегию', 'bundle'), 'strategy')
        self.assertIn('create_text', TOOL_DESCRIPTIONS['create_bundle'])
        # Words that name no document leave the model's choice alone.
        self.assertFalse(names_one_document('Task A: 39 posts'))
        self.assertTrue(names_one_document('Сделай короткую стратегию на месяц'))
        self.assertFalse(names_one_document('Сделай стратегию и контент-план'))


class Contract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = sqlite3.connect(Path(self.tmp.name) / 't.sqlite3')
        self.db.executescript('''CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT,category TEXT,description TEXT);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,project_id TEXT,role TEXT,content TEXT,created_at TEXT);
            CREATE TABLE manager_documents(id TEXT,project_id TEXT,kind TEXT,title TEXT,content TEXT,updated_at TEXT);
            CREATE TABLE ai_pending_tasks(project_id TEXT PRIMARY KEY,request TEXT NOT NULL,question TEXT NOT NULL,revision_id TEXT);
            INSERT INTO projects VALUES('a','Аптека','','');''')
        self.db.commit()

    def tearDown(self):
        self.db.close(); self.tmp.cleanup()

    def plan(self, words):
        snap = dialogue_snapshot(self.db, 'a')
        return DialogueContract(words, snap).validate(decision('create_bundle', artifact_kind='strategy'))

    def test_single_strategy_becomes_create_text_without_a_schedule_question(self):
        plan = self.plan('Сделай короткую стратегию продвижения в Instagram для этого проекта на месяц')
        self.assertEqual((plan.action['operation'], plan.action['artifact_kind']), ('create_text', 'strategy'))
        self.assertTrue(any(n.get('basis') == 'owner_words_ask_for_one_document' for n in plan.normalizations))

    def test_unnamed_request_keeps_the_bundle(self):
        with self.assertRaises(ValueError):
            self.plan('Подготовь всё на месяц, 12 постов')

    def test_real_bundle_still_needs_its_schedule(self):
        with self.assertRaises(ValueError) as caught:
            self.plan('Сделай стратегию и контент-план на месяц')
        self.assertIn('schedule', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
