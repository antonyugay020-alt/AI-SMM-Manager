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
            week2 = (date.today() + timedelta(days=9)).strftime('%d.%m.%Y')
            # Like the model writes an extension: one table per week (owner run 1.3-rc2).
            self.db.execute('INSERT INTO manager_documents VALUES(?,?,?,?,?,?,?)',
                            ('cal' + turn, 'p1', 'calendar', 'Контент-план продлён',
                             f'## Неделя 1\n\n| Дата | Рубрика | Формат | Подпись |\n|---|---|---|---|\n'
                             f'| {day} | Советы | Reels | Доставка за час |\n\n'
                             f'## Неделя 2\n\n| Дата | Рубрика | Формат | Подпись |\n|---|---|---|---|\n'
                             f'| {week2} | Акции | Пост | Скидки недели |\n', '1', turn))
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


class SelectiveRun(unittest.TestCase):
    """The owner pays only for what is new: by default the self-test runs the focus steps."""

    def args(self, *argv):
        return st.parse(list(argv))

    def test_default_is_the_focus_and_one_session(self):
        args = self.args()
        self.assertFalse(args.full)
        args.only = set(st.FOCUS_STEPS)
        self.assertEqual(st.session_plan(args), ((1, 3 * 3600),))
        self.assertTrue(st.FOCUS_STEPS)
        self.assertTrue(set(st.FOCUS_STEPS) <= {k for k, _n, _t in st.STEPS})
        self.assertLess(st.FOCUS_COST_USD, 0.5)

    def test_full_run_keeps_both_sessions(self):
        self.assertEqual(len(st.session_plan(self.args('--full'))), 2)
        self.assertEqual(st._session_cmd(self.args('--only', 'intake,month'), Path('r'), 1)[-2:],
                         ['--only', 'intake,month'])

    def test_orchestrate_asks_no_paid_extras_in_a_selective_run(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            args = self.args('--home', tmp, '--no-open')
            seen = {}

            def fake_child(cmd, env, log, timeout):
                seen.setdefault('cmds', []).append(cmd)
                return 0
            with mock.patch.object(st, 'preflight', return_value={'claude_key': True, 'version': 'x'}), \
                    mock.patch.object(st, 'fetch_assets', side_effect=AssertionError('no downloads')), \
                    mock.patch.object(st, 'run_child', fake_child), \
                    mock.patch('builtins.input', side_effect=['д']) as asked, \
                    mock.patch.object(st, 'write_report', return_value=Path(tmp) / 'r.html'), \
                    mock.patch.object(st, 'pack', return_value=Path(tmp) / 'r.zip'):
                st.orchestrate(args)
            self.assertEqual(asked.call_count, 1)        # only «Начать?», not the 34 GB chat models
            self.assertEqual(len(seen['cmds']), 1)        # no restart session
            self.assertIn(','.join(sorted(st.FOCUS_STEPS)), seen['cmds'][0])
            run = next(Path(tmp, 'self_test').iterdir())
            state = json.loads((run / 'state.json').read_text(encoding='utf-8'))
            self.assertEqual(state['only'], sorted(st.FOCUS_STEPS))

    def test_needs_project(self):
        session = SimpleNamespace()
        self.assertFalse(st.Session.needs_project(session, {'intake'}))
        self.assertTrue(st.Session.needs_project(session, {'intake', 'month'}))
        self.assertTrue(st.Session.needs_project(session, set(st.FOCUS_STEPS)))


class IntakeSamples(unittest.TestCase):
    def test_folder_has_old_formats_and_a_scan(self):
        import project_intake as intake
        with tempfile.TemporaryDirectory() as tmp:
            folder, archive = st.make_intake_folder(Path(tmp))
            items = {i.name: i for i in intake.scan([folder])}
            self.assertEqual(len([p for p in folder.rglob('*') if p.is_file()]), 10)
            self.assertIn('Советы фармацевта', items['Бриф 2024.doc'].text)
            self.assertIn('Ноябрь', items['отчёт сентябрь.xls'].text)
            scan = items['скан прайса.png']
            self.assertTrue(scan.needs_ocr)
            self.assertEqual(scan.kind, 'media')   # a document only once its text is read
