"""1.3 (Q35): stored tasks run one by one, with one price for the whole chain."""
import json
import sys
import tempfile
import unittest
from types import SimpleNamespace
from datetime import date
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import task_chain as tc  # noqa: E402
from assistant_tasks import add_tasks, list_tasks  # noqa: E402
from test_rc2_project_launch import FakeStudio  # noqa: E402


def task(title, section='other', details=''):
    return {'id': 1, 'title': title, 'section': section, 'details': details}


class WhoDoesIt(unittest.TestCase):
    def test_owner_work(self):
        for title in ('Снять сторис про доставку в субботу', 'Позвонить поставщику витаминов',
                      'Опубликовать пост про акцию', 'Сфотографировать витрину', 'Договориться с блогером',
                      'Купить подставку для съёмки'):
            self.assertEqual(tc.who_does(task(title, 'tasks')), 'owner', title)

    def test_assistant_work(self):
        for title, section in (('Обнови стратегию с учётом зимнего спроса', 'strategy'),
                               ('Продли контент-план на 2 недели', 'calendar'),
                               ('Подбери хэштеги для поста про витамины', 'other'),
                               ('Сделай фото витрины теплее', 'media'),
                               ('Обрежь видео про доставку до 15 секунд', 'media'),
                               ('Напиши отчёт за неделю', 'analytics')):
            self.assertEqual(tc.who_does(task(title, section)), 'self', title)

    def test_unknown_stays_with_the_owner(self):
        self.assertEqual(tc.who_does(task('Витамины зимой', 'other')), 'owner')


class Estimates(unittest.TestCase):
    def test_documents_paid_media_and_free_steps(self):
        rows = [dict(task('Продли контент-план на 2 недели', 'calendar'), id=1),
                dict(task('Сделай фото витрины в стиле акварели', 'media'), id=2),
                dict(task('Сделай фото витрины теплее', 'media'), id=3),
                dict(task('Первые 3 секунды видео в стиле мультфильма', 'media'), id=4),
                dict(task('Подбери хэштеги для поста', 'other'), id=5),
                dict(task('Снять сторис', 'tasks'), id=6)]
        with mock.patch.object(tc, '_photo_price', return_value=0.04):
            mine, theirs = tc.plan_chain(rows, provider='kie')
        by_id = {t.id: t for t in mine}
        self.assertEqual([t.id for t in theirs], [6])
        self.assertEqual((by_id[1].kind, by_id[1].estimate), ('document', 0.17))
        self.assertEqual((by_id[2].kind, by_id[2].paid, by_id[2].estimate), ('photo', True, 0.04))
        self.assertEqual((by_id[3].paid, by_id[3].estimate), (False, 0.0))
        self.assertEqual((by_id[4].kind, by_id[4].estimate), ('video', tc.VIDEO_STEP_ESTIMATE_USD))
        self.assertEqual(by_id[5].estimate, 0.0)
        self.assertEqual(tc.total(mine), round(0.17 + 0.04 + tc.VIDEO_STEP_ESTIMATE_USD, 2))

    def test_local_mode_writes_documents_free(self):
        mine, _ = tc.plan_chain([task('Продли контент-план', 'calendar')], local=True)
        self.assertEqual(mine[0].estimate, 0.0)

    def test_price_margin(self):
        self.assertTrue(tc.covered(0.76, 1.14))
        self.assertFalse(tc.covered(0.76, 1.15))
        self.assertFalse(tc.covered(0.0, 0.01))   # a step estimated free asks as usual
        self.assertFalse(tc.covered(0.5, 'x'))

    def test_card_says_price_and_owner_tasks(self):
        mine, theirs = tc.plan_chain([dict(task('Продли контент-план', 'calendar'), id=1),
                                      dict(task('Снять сторис', 'tasks'), id=2)])
        text = tc.card_text(mine, theirs, pending_consent=True)
        self.assertIn('около $0.17', text)
        self.assertIn('Остаются вам (1): Снять сторис', text)
        self.assertIn('больше чем в 1,5 раза', text)
        self.assertIn('разрешение на отправку', text)


class Phrases(unittest.TestCase):
    def test_run_and_stop(self):
        for words in ('Выполни задачи', 'выполни все задачи!', 'Запусти отложенные задания'):
            self.assertTrue(tc.is_run_request(words), words)
        for words in ('Выполни задачу снять сторис', 'Добавь задачу снять сторис', 'Сделай контент-план'):
            self.assertFalse(tc.is_run_request(words), words)
        self.assertTrue(tc.is_stop_request('Останови задачи'))
        self.assertFalse(tc.is_stop_request('Останови запуск'))


class ChainStudio(FakeStudio):
    def __init__(self, folder):
        super().__init__()
        self.folder = Path(folder)
        (self.folder / 'drafts').mkdir()
        self.last_task_error = ''
        outer = self

        class Core:
            def workspace(self, pid):
                return outer.folder
        self.core = Core()
        # «Обработка контента»: the files and the edited one (1.4: a media task selects its file).
        self.asset_paths, self.working_sources = [], []
        self.source = SimpleNamespace(path=None)

        class Sources:
            def setCurrentRow(self, row):
                outer.source.path = outer.working_sources[row]
        self.source_list = Sources()

    def add_working_sources(self, paths):
        for path in paths:
            if path not in self.working_sources:
                self.working_sources.append(path)

    def operation(self, op):
        path = self.folder / 'drafts' / f'dialogue_turn_{self.task_dialogue_turn_id}.json'
        path.write_text(json.dumps({'decision': {'operation': op}}), encoding='utf-8')


class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = ChainStudio(self.tmp.name)
        add_tasks(self.studio.db, 'p1', [{'title': 'Продли контент-план на 2 недели', 'section': 'calendar'},
                                         {'title': 'Снять сторис про доставку', 'section': 'tasks'},
                                         {'title': 'Подбери хэштеги для поста про витамины', 'section': 'other'}])
        self.chain = tc.TaskChain(self.studio)

    def tearDown(self):
        self.tmp.cleanup()

    def start(self):
        mine, theirs = self.chain.plan('p1')
        self.assertEqual([t.title for t in theirs], ['Снять сторис про доставку'])
        self.assertTrue(self.chain.start('p1', mine))

    def statuses(self):
        return {t['title']: t['status'] for t in list_tasks(self.studio.db, 'p1', status=None)}

    def test_runs_in_order_and_marks_done(self):
        self.start()
        self.assertEqual(self.studio.sent, ['Продли контент-план на 2 недели'])
        self.assertTrue(self.chain.owns('t1'))
        self.assertEqual(self.statuses()['Продли контент-план на 2 недели'], 'doing')
        self.studio.operation('create_text')
        self.studio.finish()
        self.chain.poll()
        self.assertEqual(self.studio.sent[-1], 'Подбери хэштеги для поста про витамины')
        self.studio.operation('respond')
        self.studio.finish()
        self.chain.poll()
        self.assertFalse(self.chain.active)
        self.assertEqual(self.statuses(), {'Продли контент-план на 2 недели': 'done',
                                           'Снять сторис про доставку': 'todo',
                                           'Подбери хэштеги для поста про витамины': 'done'})
        self.assertIn('Задачи выполнены: 2 из 2', self.studio.chat[-1][1])

    def test_a_question_waits_for_the_owner(self):
        self.start()
        self.studio.operation('clarify')
        self.studio.finish()
        self.chain.poll()
        self.assertTrue(self.chain.active)
        self.assertIn('ждёт вашего ответа', self.studio.chat[-1][1])
        self.chain.poll()
        self.assertEqual(len(self.studio.sent), 1)
        # The owner answers: a new turn of the same project.
        self.studio.message.setPlainText('На две недели с 1 января')
        self.studio.send_message()
        self.studio.operation('create_text')
        self.studio.finish()
        self.chain.poll()
        self.assertEqual(self.statuses()['Продли контент-план на 2 недели'], 'done')
        self.assertEqual(self.studio.sent[-1], 'Подбери хэштеги для поста про витамины')

    def test_failure_stops_and_keeps_the_rest(self):
        self.start()
        self.studio.last_task_error = 'Kie не отвечает'
        self.studio.finish('failed')
        self.chain.poll()
        self.assertFalse(self.chain.active)
        self.assertEqual(self.statuses()['Продли контент-план на 2 недели'], 'todo')
        self.assertEqual(self.statuses()['Подбери хэштеги для поста про витамины'], 'todo')
        self.assertIn('Kie не отвечает', self.studio.chat[-1][1])

    def test_stale_error_is_not_reported(self):
        self.studio.last_task_error = 'старая ошибка'
        self.start()
        self.assertEqual(self.studio.last_task_error, '')

    def test_project_switch_stops(self):
        self.start()
        self.studio.current_project = 'p2'
        self.chain.poll()
        self.assertFalse(self.chain.active)
        self.assertEqual(self.statuses()['Продли контент-план на 2 недели'], 'todo')

    def test_paid_step_within_and_over_the_estimate(self):
        rows = [dict(task('Первые 3 секунды видео в стиле мультфильма', 'media'), id=9)]
        mine, _ = tc.plan_chain(rows)
        clip = Path(self.tmp.name) / 'clip.mp4'
        clip.write_bytes(b'v')
        from dataclasses import replace
        self.chain.start('p1', [replace(mine[0], media=str(clip))])
        self.assertTrue(self.chain.covers(1.0))
        self.assertIn('в пределах одобренной оценки', self.studio.chat[-1][1])
        self.assertFalse(self.chain.covers(1.2))

    def test_no_paid_cover_outside_a_chain(self):
        self.assertFalse(self.chain.covers(0.01))

    def test_chat_phrases(self):
        with mock.patch.object(tc.TaskChain, 'offer') as offer:
            self.assertTrue(self.chain.intercept('Выполни задачи'))
        offer.assert_called_once_with('p1')
        self.assertFalse(self.chain.intercept('Сделай контент-план'))
        self.start()
        self.assertTrue(self.chain.intercept('Останови задачи'))
        self.assertFalse(self.chain.active)

    def test_card_runs_only_the_ticked_tasks(self):
        class Dialog:
            choice = tc.RUN

            def __init__(self, mine):
                self.mine = mine

            def selected(self):
                return self.mine[1:]
        with mock.patch.object(tc, 'make_dialog', lambda text, mine, parent=None, **kw: Dialog(mine)), \
                mock.patch.object(self.chain, '_exec', lambda d: None):
            self.chain.offer('p1')
        self.assertEqual(self.studio.sent, ['Подбери хэштеги для поста про витамины'])


class Wiring(unittest.TestCase):
    def test_advice_offers_the_chain(self):
        import sqlite3
        import project_advisor as adv
        from test_rc2_project_launch import make_db
        db = make_db()
        db.execute("INSERT INTO manager_documents VALUES('d1','p1','strategy','С','т','1','1')")
        add_tasks(db, 'p1', [{'title': 'Продли контент-план на 2 недели', 'section': 'calendar'}])
        items = adv.urgent_items(db, 'p1', today=date(2027, 1, 5))
        chain = [i for i in items if i.action == 'chain']
        self.assertEqual(len(chain), 1)
        self.assertIn('Продли контент-план', chain[0].text)

    def test_studio_hooks(self):
        import inspect
        import app
        import assistant_controller
        import video_edit_worker
        self.assertIn('self.task_chain = TaskChain(self)', inspect.getsource(app.Studio.__init__))
        self.assertIn('chain.intercept(msg)', inspect.getsource(app.Studio.send_message))
        self.assertIn('chain.covers(price)', inspect.getsource(app.Studio.cloud_generate))
        self.assertIn('chain.owns(plan.turn_id)', inspect.getsource(assistant_controller.AssistantController.card_gate))
        self.assertIn('chain.covers(sum(q.usd for q in quotes))', inspect.getsource(video_edit_worker.confirm_cloud))


if __name__ == '__main__':
    unittest.main()
