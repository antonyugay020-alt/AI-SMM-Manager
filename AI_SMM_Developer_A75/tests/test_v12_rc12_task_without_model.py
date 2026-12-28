"""1.2-rc12 (owner self-test rc11): «Добавь задачу …» is saved even when the chat model times out."""
import inspect
import unittest
import dialogue_runtime
from assistant_controller import task_without_model


class TaskWithoutModel(unittest.TestCase):
    def test_saved_from_words_only_when_the_model_failed(self):
        words = 'Добавь задачу снять сторис про доставку в субботу'
        task = task_without_model(words, failed=True)
        self.assertEqual(task['section'], 'tasks')
        self.assertIn('сторис', task['title'].casefold())
        self.assertIsNone(task_without_model(words, failed=False))

    def test_other_requests_still_fail_honestly(self):
        for words in ('Сделай короткую стратегию на месяц', 'Составь задачи на съёмки на неделю',
                      'Открой стратегию'):
            self.assertIsNone(task_without_model(words, failed=True), words)

    def test_dialogue_answer_is_capped(self):
        src = inspect.getsource(dialogue_runtime.understand_dialogue)
        self.assertIn("'num_predict':DIALOGUE_NUM_PREDICT", src)
        self.assertGreaterEqual(dialogue_runtime.DIALOGUE_NUM_PREDICT, 1500)


class ControllerSave(unittest.TestCase):
    def test_saves_the_task_and_says_why(self):
        import sqlite3
        import assistant_controller as ac
        from assistant_tasks import list_tasks
        db = sqlite3.connect(':memory:')
        replies, records = [], []

        class Status:
            def setText(self, text):
                records.append(('status', text))

        class Core:
            def workspace(self, pid):
                return '/tmp/x'

        class Studio:
            pass
        studio = Studio()
        studio.db, studio.core, studio.ai_status = db, Core(), Status()
        studio._dialogue_reply = lambda text, complete_turn=False: replies.append((text, complete_turn))
        studio._record_dialogue_projection = lambda ws, turn, **state: records.append(state)
        controller = ac.AssistantController(studio)
        controller.sync_tasks_document = lambda _pid: None
        task = task_without_model('Добавь задачу снять сторис про доставку в субботу', failed=True)
        controller.save_task_without_model('p1', 't1', task)
        self.assertEqual([t['title'] for t in list_tasks(db, 'p1')], [task['title']])
        self.assertTrue(replies[0][1])
        self.assertIn('Сохранено в «Задачи»', replies[0][0])
        self.assertIn({'status': 'saved_to_tasks_without_model', 'side_effects': False}, records)

    def test_studio_uses_the_fallback_before_reporting_failure(self):
        import app
        src = inspect.getsource(app.Studio._apply_dialogue_finished)
        self.assertLess(src.index('save_task_without_model'), src.index("'Не удалось понять сообщение: '"))


if __name__ == '__main__':
    unittest.main()
