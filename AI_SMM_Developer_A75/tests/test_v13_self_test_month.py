"""1.3: the self-test step «month of work» drives the real task chain and the advisor."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import owner_self_test as st  # noqa: E402
import task_chain as tc  # noqa: E402
from test_rc2_project_launch import FakeStudio, add_doc  # noqa: E402


class MonthStudio(FakeStudio):
    """The chain sends each task; a fake «model» answers: a calendar document, a reply or a question."""

    def __init__(self, folder, *, ask_first=False):
        super().__init__()
        self.folder = Path(folder)
        (self.folder / 'drafts').mkdir()
        self.last_task_error = ''
        self.ask_first = ask_first
        outer = self
        self.core = SimpleNamespace(workspace=lambda pid: outer.folder)
        self.task_chain = tc.TaskChain(self)
        self.shown = []

    def refresh_projects(self, pid):
        pass

    def show_section(self, key):
        self.shown.append(key)

    def send_message(self):
        text = self.message.toPlainText()
        super().send_message()
        turn = self.task_dialogue_turn_id
        if self.ask_first and 'контент-план' in text:
            self.ask_first = False
            op = 'clarify'
        elif 'контент-план' in text or text == st.MONTH_ANSWER:
            from datetime import date, timedelta
            day = (date.today() + timedelta(days=1)).strftime('%d.%m.%Y')
            self.db.execute('INSERT INTO manager_documents VALUES(?,?,?,?,?,?,?)',
                            ('cal' + turn, 'p1', 'calendar', 'Контент-план продлён',
                             f'| Дата | Рубрика | Формат | Подпись |\n|---|---|---|---|\n'
                             f'| {day} | Советы | Reels | Доставка за час |\n', '1', turn))
            self.db.commit()
            op = 'create_text'
        else:
            op = 'respond'
        (self.folder / 'drafts' / f'dialogue_turn_{turn}.json').write_text(
            json.dumps({'decision': {'operation': op}}), encoding='utf-8')
        self.finish()


class Harness:
    def __init__(self, studio):
        self.studio, self.db, self.chat = studio, studio.db, []
        self.state = {'pid': 'p1'}

    month = st.Session.month
    docs = st.Session.docs

    def pump(self, n=6, delay=0):
        self.studio.task_chain.poll()

    def wait(self, condition, timeout, step=0.2):
        for _ in range(50):
            if condition():
                return True
            self.pump()
        return condition()

    def busy(self):
        return False

    def send(self, text):
        self.studio.message.setPlainText(text)
        self.studio.send_message()
        return self.studio.task_dialogue_turn_id

    def shot(self, name):
        return None


class MonthStep(unittest.TestCase):
    def run_month(self, **kw):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            studio = MonthStudio(tmp, **kw)
            add_doc(studio.db, 's1', 'strategy', 'Стратегия')
            harness = Harness(studio)
            details = harness.month([])
            return details, studio

    def test_chain_runs_the_assistant_tasks_and_leaves_the_shooting(self):
        details, studio = self.run_month()
        self.assertEqual(details['статусы'], {'Продли контент-план на 2 недели': 'done',
                                              'Подбери 10 хэштегов для поста про доставку лекарств': 'done',
                                              'Снять сторис про доставку в субботу': 'todo'})
        self.assertEqual(details['задачи в карточке'], ['Продли контент-план на 2 недели',
                                                         'Подбери 10 хэштегов для поста про доставку лекарств'])
        self.assertRegex(details['карточка'], 'Оценка стоимости|Платных шагов не ожидается')
        self.assertIn('Остаются вам (1): Снять сторис', details['карточка'])
        self.assertEqual(details['новый контент-план'], ['Контент-план продлён'])
        self.assertFalse(details['ассистент переспросил'])
        self.assertEqual(set(details['советы']), {'через 7 дн.', 'через 14 дн.', 'через 28 дн.'})

    def test_a_question_is_answered_once(self):
        details, studio = self.run_month(ask_first=True)
        self.assertTrue(details['ассистент переспросил'])
        self.assertIn(st.MONTH_ANSWER, studio.sent)
        self.assertEqual(details['статусы']['Продли контент-план на 2 недели'], 'done')

    def test_step_is_registered(self):
        self.assertIn('month', st.TITLES)
        self.assertGreater(st.STEP_HANG_LIMITS['month'], st.MONTH_TIMEOUT)


if __name__ == '__main__':
    unittest.main()
