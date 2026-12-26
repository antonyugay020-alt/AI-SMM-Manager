"""rc2: «Запуск проекта» — стартовый комплект одной командой."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import project_advisor as adv
import project_launch as L



def setUpModule():
    # 26.12.2026: direct Anthropic/OpenAI are a reserve the owner allows per session.
    # These tests exercise those transports, so the reserve is allowed here.
    import direct_fallback
    direct_fallback.allow(True)


def tearDownModule():
    import direct_fallback
    direct_fallback.allow(False)

def make_db():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT, description TEXT)')
    db.execute('''CREATE TABLE manager_documents(id TEXT PRIMARY KEY, project_id TEXT, kind TEXT,
                  title TEXT, content TEXT, created_at TEXT, updated_at TEXT)''')
    db.execute('''CREATE TABLE ai_task_intake(intake_id TEXT, project_id TEXT, dialogue_turn_id TEXT,
                  state TEXT)''')
    db.execute("INSERT INTO projects VALUES('p1','Аптека','')")
    db.commit()
    return db


def add_doc(db, doc_id, kind, title='Документ', updated='1'):
    db.execute('INSERT OR REPLACE INTO manager_documents VALUES(?,?,?,?,?,?,?)',
               (doc_id, 'p1', kind, title, 'текст', '1', updated))
    db.commit()


class Composer:
    def __init__(self):
        self.text = ''

    def toPlainText(self):
        return self.text

    def setPlainText(self, text):
        self.text = text

    def clear(self):
        self.text = ''


class FakeAssistant:
    def __init__(self):
        self.synced = []

    def sync_tasks_document(self, project_id):
        self.synced.append(project_id)


class FakeStudio:
    """Только то, что launcher читает у окна программы."""

    def __init__(self):
        self.db = make_db()
        self.current_project = 'p1'
        self.message = Composer()
        self.chat = []
        self.sent = []
        self.assistant = FakeAssistant()
        self.task_dialogue_turn_id = None
        self.refuse = False

    def append_chat(self, who, text):
        self.chat.append((who, text))

    def send_message(self):
        if self.refuse:
            return
        text = self.message.toPlainText()
        turn = f't{len(self.sent) + 1}'
        self.sent.append(text)
        self.task_dialogue_turn_id = turn
        self.db.execute("INSERT INTO ai_task_intake VALUES(?,?,?,'resolving')", ('i' + turn, 'p1', turn))
        self.db.commit()
        self.message.clear()

    def finish(self, state='resolved'):
        self.db.execute('UPDATE ai_task_intake SET state=? WHERE dialogue_turn_id=?',
                        (state, self.task_dialogue_turn_id))
        self.db.commit()


class PhraseTests(unittest.TestCase):
    def test_launch_phrases_are_recognised_with_wishes(self):
        cases = {
            'Запусти ведение проекта': '',
            'запусти проект, упор на доставку': 'упор на доставку',
            'Давай, запусти ведение проекта и без медицинских обещаний': 'без медицинских обещаний',
            'Начни вести проект': '',
            'Сделай стартовый комплект': '',
            'Сделай всё для запуска проекта': '',
        }
        for text, wishes in cases.items():
            with self.subTest(text=text):
                self.assertTrue(L.is_launch_request(text))
                self.assertEqual(L.wishes_from(text), wishes)

    def test_ordinary_messages_and_questions_are_not_launches(self):
        for text in ('как запустить проект?', 'сделай стратегию', 'Сделай контент-план на неделю',
                     'запуск рекламы в субботу', 'Составь план запуска аккаунта на месяц', ''):
            with self.subTest(text=text):
                self.assertFalse(L.is_launch_request(text))

    def test_stop_phrase(self):
        self.assertTrue(L.is_stop_request('Останови запуск'))
        self.assertTrue(L.is_stop_request('отмени запуск проекта'))
        self.assertFalse(L.is_stop_request('запусти проект'))

    def test_step_messages_do_not_trigger_the_compound_bundle(self):
        # Шаги идут по одному: контент-план не должен пересоздавать стратегию.
        from compound_tasks import is_compound_request
        for step in L.build_steps(L.STEP_KEYS, 'упор на доставку'):
            with self.subTest(step=step.key):
                self.assertFalse(is_compound_request(step.message))
                self.assertFalse(L.is_launch_request(step.message))
                self.assertIn('Пожелания владельца: упор на доставку', step.message)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.db = make_db()

    def test_needs_launch_and_suggested_steps(self):
        self.assertTrue(L.needs_launch(self.db, 'p1'))
        self.assertEqual(L.suggested_keys(self.db, 'p1'), L.STEP_KEYS)
        add_doc(self.db, 'x', 'tasks', title=L.TASKS_DOCUMENT_TITLE)  # служебный, не считается
        self.assertTrue(L.needs_launch(self.db, 'p1'))
        add_doc(self.db, 's', 'strategy')
        self.assertFalse(L.needs_launch(self.db, 'p1'))
        self.assertEqual(L.suggested_keys(self.db, 'p1'), ('plans', 'calendar', 'tasks'))

    def test_produced_detects_new_or_changed_documents_only(self):
        add_doc(self.db, 'old', 'plans', updated='1')
        before = L.documents_of(self.db, 'p1', 'plans')
        self.assertIsNone(L.produced(self.db, 'p1', 'plans', before))
        add_doc(self.db, 'old', 'plans', updated='2')
        self.assertEqual(L.produced(self.db, 'p1', 'plans', before), 'old')
        before = L.documents_of(self.db, 'p1', 'tasks')
        add_doc(self.db, 'svc', 'tasks', title=L.TASKS_DOCUMENT_TITLE)
        self.assertIsNone(L.produced(self.db, 'p1', 'tasks', before))
        add_doc(self.db, 'shoot', 'tasks', title='Съёмки')
        self.assertEqual(L.produced(self.db, 'p1', 'tasks', before), 'shoot')

    def test_cost_line(self):
        self.assertIn('$', L.estimate_text(self.db, 'p1', 4, environ={'ANTHROPIC_API_KEY': 'k'}))
        self.assertIn('локальной модели', L.estimate_text(self.db, 'p1', 4, environ={}))

    def test_advisor_offers_launch_for_an_empty_project(self):
        adv.install(self.db) if hasattr(adv, 'install') else None
        keys = [a.key for a in adv.urgent_items(self.db, 'p1', today=date(2026, 12, 20))]
        self.assertEqual(keys, ['launch'])
        add_doc(self.db, 'c', 'calendar')
        keys = [a.key for a in adv.urgent_items(self.db, 'p1', today=date(2026, 12, 20))]
        self.assertNotIn('launch', keys)
        self.assertIn('gap:strategy', keys)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.s = FakeStudio()
        self.launcher = L.ProjectLauncher(self.s)
        self.launcher._start_timer = lambda: None

    def test_runs_steps_in_order_and_only_after_each_document_exists(self):
        steps = L.build_steps(('strategy', 'plans', 'calendar'))
        self.s.message.setPlainText('черновик владельца')
        self.assertTrue(self.launcher.start('p1', steps))
        self.assertEqual(len(self.s.sent), 1)
        self.assertIn('SMM-стратегию', self.s.sent[0])
        self.assertEqual(self.s.message.toPlainText(), 'черновик владельца')  # черновик не потерян
        self.assertTrue(self.launcher.owns('t1'))
        self.assertFalse(self.launcher.owns('t9'))
        self.launcher.poll()                        # ещё идёт — ничего не отправляем
        self.assertEqual(len(self.s.sent), 1)
        add_doc(self.s.db, 'st', 'strategy')
        self.s.finish()
        self.launcher.poll()
        self.assertEqual(len(self.s.sent), 2)
        self.assertIn('план запуска', self.s.sent[1])
        add_doc(self.s.db, 'pl', 'plans'); self.s.finish(); self.launcher.poll()
        add_doc(self.s.db, 'cp', 'calendar'); self.s.finish(); self.launcher.poll()
        self.assertFalse(self.launcher.active)
        self.assertIn('Запуск проекта завершён', self.s.chat[-1][1])
        self.assertEqual([who for who, _ in self.s.chat].count('Система'), len(self.s.chat))

    def test_a_question_pauses_until_the_document_appears(self):
        self.launcher.start('p1', L.build_steps(('strategy', 'plans')))
        self.s.finish('resolved')                   # ассистент задал вопрос, документа нет
        self.launcher.poll()
        self.assertTrue(self.launcher.waiting)
        self.assertIn('ждёт вашего ответа', self.s.chat[-1][1])
        self.launcher.poll()                        # сообщение не повторяется
        self.assertEqual(sum('ждёт вашего ответа' in t for _, t in self.s.chat), 1)
        add_doc(self.s.db, 'st', 'strategy')        # владелец ответил — документ готов
        self.launcher.poll()
        self.assertFalse(self.launcher.waiting)
        self.assertEqual(len(self.s.sent), 2)

    def test_failure_stops_and_saves_the_rest_to_tasks(self):
        from assistant_tasks import list_tasks
        self.launcher.start('p1', L.build_steps(L.STEP_KEYS))
        self.s.finish('failed')
        self.launcher.poll()
        self.assertFalse(self.launcher.active)
        titles = [t['title'] for t in list_tasks(self.s.db, 'p1')]
        self.assertEqual(titles, [s[1] for s in L.STEPS])
        self.assertEqual(self.s.assistant.synced, ['p1'])

    def test_switching_project_or_stop_phrase_stops_the_launch(self):
        self.launcher.start('p1', L.build_steps(('strategy', 'plans')))
        self.s.current_project = 'p2'
        self.launcher.poll()
        self.assertFalse(self.launcher.active)
        self.assertIn('выбран другой проект', self.s.chat[-1][1])
        self.s.current_project = 'p1'
        self.launcher.start('p1', L.build_steps(('strategy',)))
        self.assertTrue(self.launcher.intercept('Останови запуск'))
        self.assertFalse(self.launcher.active)

    def test_busy_window_defers_sending(self):
        self.s.refuse = True                        # окно занято другой операцией
        self.launcher.start('p1', L.build_steps(('strategy',)))
        self.assertEqual(self.s.sent, [])
        self.assertIsNone(self.launcher.turn_id)
        self.s.refuse = False
        self.launcher.poll()
        self.assertEqual(len(self.s.sent), 1)

    def test_offer_runs_only_after_confirmation(self):
        class Dialog:
            choice = L.CANCEL
            def exec(self):
                return 0
            def selected_keys(self):
                return ('strategy', 'calendar')
            def wishes_text(self):
                return 'упор на доставку'
        original = L.make_dialog
        try:
            L.make_dialog = lambda *a, **k: Dialog()
            self.assertEqual(self.launcher.offer('p1'), L.CANCEL)   # «Не сейчас» — ничего не запущено
            self.assertEqual(self.s.sent, [])
            self.assertIsNone(self.launcher.offer('p1'))            # новый проект предлагаем один раз
            Dialog.choice = L.RUN
            self.assertTrue(self.launcher.intercept('запусти ведение проекта'))
            self.assertEqual(len(self.s.sent), 1)
            self.assertIn('Пожелания владельца: упор на доставку', self.s.sent[0])
            self.assertEqual([s.key for s in self.launcher.steps], ['strategy', 'calendar'])
        finally:
            L.make_dialog = original


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(200, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox, QDialog
QMessageBox.warning = staticmethod(lambda *a, **k: None)
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
import app as appmod
import project_launch as L
qapp = QApplication.instance() or QApplication([])
seen = []
choices = [L.SAVE, L.RUN]
def fake_exec(self, dialog):
    seen.append({'title': dialog.windowTitle(),
                 'boxes': [b.text() for b, _ in dialog.boxes],
                 'checked': list(dialog.selected_keys()), 'wishes': dialog.wishes_text()})
    dialog.choice = choices.pop(0)
L.ProjectLauncher._exec = fake_exec
def dialog_exec(self):
    self.name.setText('Аптека rc2'); self.description.setPlainText('Сеть аптек')
    return QDialog.Accepted
appmod.ProjectDialog.exec = dialog_exec
def pump(n=8):
    for _ in range(n):
        qapp.processEvents(); time.sleep(0.02)
studio = appmod.Studio(); studio.resize(1400, 900); studio.show(); pump()
studio.add_project()
for _ in range(50):
    pump(1)
    if seen: break
pid = studio.current_project
out = {'offer': seen[:1]}
out['tasks_after_save'] = [r[0] for r in studio.db.execute(
    "SELECT title FROM assistant_tasks WHERE project_id=? ORDER BY id", (pid,))]
studio.show_section('overview'); pump()
out['advice'] = [a.key for a in studio.management.panel.items]
studio.message.setPlainText('Запусти ведение проекта, упор на доставку')
studio.send_message(); pump()
out['second'] = seen[1:]
out['active'] = studio.launcher.active
out['chat_sent'] = [r[0] for r in studio.db.execute(
    "SELECT content FROM messages WHERE project_id=? AND role='user' ORDER BY id", (pid,))]
out['owns'] = studio.launcher.owns(studio.task_dialogue_turn_id)
# Без модели шаг завершится ошибкой: запуск должен остановиться и сохранить шаги.
for _ in range(1500):
    pump(1); studio.launcher.poll()
    if not studio.launcher.active: break
out['stopped'] = not studio.launcher.active
out['tasks_final'] = studio.db.execute(
    "SELECT COUNT(*) FROM assistant_tasks WHERE project_id=? AND status='todo'", (pid,)).fetchone()[0]
print('RESULT' + json.dumps(out, ensure_ascii=False), flush=True)
''')


class StudioLaunchTests(unittest.TestCase):
    def test_real_window_offer_on_new_project_and_launch_from_chat(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='',
                       OLLAMA_HOST='http://127.0.0.1:9')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=400)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        offer = out['offer'][0]
        self.assertEqual(offer['title'], 'Запуск проекта')
        self.assertEqual(len(offer['boxes']), 4)
        self.assertEqual(offer['checked'], list(L.STEP_KEYS))
        self.assertEqual(out['tasks_after_save'], [s[1] for s in L.STEPS])
        self.assertIn('launch', out['advice'])
        self.assertEqual(out['second'][0]['wishes'], 'упор на доставку')
        self.assertTrue(out['active'])
        self.assertTrue(out['owns'])
        self.assertEqual(out['chat_sent'][-1].split('\n')[0], L.STEPS[0][3])
        self.assertTrue(out['stopped'])
        self.assertEqual(out['tasks_final'], 4)     # сохранённые шаги не задваиваются


if __name__ == '__main__':
    unittest.main()
