"""rc12: fixes from the owner rc11 self-test (21.12.2026)."""
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import document_model as dm
import project_launch as L
import publication_posts as pp

HERE = Path(__file__).resolve().parent

BLOCK_PLAN = """Контент-план на 7 дней, день 1 — завтра.

Сводная сетка:
• День 1, завтра — «Узнаваемость в районе» — рубрика «Знакомство с аптекой».
• День 2 — «Узнаваемость в районе» — рубрика «Фармацевт рядом».

День 1, завтра
Этап: «Узнаваемость в районе».
Рубрика: «Знакомство с аптекой».
Подпись: «Здравствуйте! Мы — сетевая аптека из трёх точек».
Призыв к действию: «Подпишитесь на аккаунт».
Хэштеги: #здоровьерядом #аптеканарайоне #аптека.

**День 2 — Reels**
Рубрика: «Фармацевт рядом».
Подпись: «Консультация фармацевта бесплатная».
Призыв к действию: «Сохраните пост».

Ограничения для всех публикаций: без обещаний вылечить.
"""

NUMBERED_TASKS = """Съёмочные задачи к недельному контент-плану.

Общие задачи на съёмку:
• Подготовить штатив.

1. День 1 — Reels. Рубрика и этап: знакомство. Тема: «Аптека рядом: о чём спросить фармацевта». Формат: 9:16, 28 с.
| № | Кадр | План | Длительность |
|---|---|---|---|
| 1 | Вывеска | Общий | 3 с |

2. День 2 — пост-карусель. Тема: «Консультация фармацевта».
"""


class BlockContentPlanTest(unittest.TestCase):
    def test_day_blocks_become_posts(self):
        posts = dm.content_posts(BLOCK_PLAN)
        self.assertEqual(len(posts), 2)  # the bullet grid lines are not posts
        self.assertEqual(posts[0].when, 'День 1, завтра')
        self.assertEqual(posts[0].topic, 'Знакомство с аптекой')
        self.assertEqual(posts[0].caption, 'Здравствуйте! Мы — сетевая аптека из трёх точек')
        self.assertEqual(posts[0].extra['Хэштеги'], '#здоровьерядом #аптеканарайоне #аптека')
        self.assertEqual(posts[1].format, 'Reels')

    def test_publications_read_block_plan(self):
        posts = pp.read_posts('D', BLOCK_PLAN, start=date(2026, 12, 22))
        self.assertEqual([p.day for p in posts], [date(2026, 12, 22), date(2026, 12, 23)])
        self.assertEqual(posts[0].cta, 'Подпишитесь на аккаунт')
        self.assertEqual(posts[0].hashtags, ['#здоровьерядом', '#аптеканарайоне', '#аптека'])
        self.assertEqual(posts[1].media_kind, 'video')

    def test_hashtags_written_back_into_block(self):
        posts = pp.read_posts('D', BLOCK_PLAN)
        text = pp.set_hashtags(BLOCK_PLAN, posts[1], ['#здоровьерядом', '#reels'])
        again = pp.read_posts('D', text)
        self.assertEqual(again[1].hashtags, ['#здоровьерядом', '#reels'])
        self.assertEqual(again[0].hashtags, posts[0].hashtags)
        text2 = pp.set_hashtags(text, again[0], ['#a'])
        self.assertEqual(pp.read_posts('D', text2)[0].hashtags, ['#a'])
        self.assertIn('Ограничения для всех публикаций', text2)

    def test_table_plan_still_preferred(self):
        text = '| День | Формат | Тема |\n|---|---|---|\n| День 1 | Пост | Знакомство |\n'
        self.assertEqual(len(dm.content_posts(text + BLOCK_PLAN)), 1)


class NumberedTasksTest(unittest.TestCase):
    def test_numbered_items_become_cards(self):
        items = dm.tasks(NUMBERED_TASKS)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].title, 'День 1 — Reels: Аптека рядом: о чём спросить фармацевта')
        self.assertEqual(items[0].due_text, 'День 1')
        self.assertEqual({i.status for i in items}, {'К работе'})

    def test_status_round_trip(self):
        item = dm.tasks(NUMBERED_TASKS)[1]
        text = dm.set_task_status(NUMBERED_TASKS, item, 'Готово')
        self.assertEqual(dm.tasks(text)[1].status, 'Готово')
        back = dm.set_task_status(text, dm.tasks(text)[1], 'К работе')
        self.assertEqual(back, NUMBERED_TASKS)

    def test_checklist_still_preferred(self):
        text = '- [ ] Снять Reels\n- [x] Купить штатив\n\n' + NUMBERED_TASKS
        self.assertEqual([i.title for i in dm.tasks(text)], ['Снять Reels', 'Купить штатив'])


class LaunchPromptsTest(unittest.TestCase):
    def test_calendar_and_tasks_ask_for_tables(self):
        prompts = {key: prompt for key, _title, _kind, prompt in L.STEPS}
        self.assertIn('«День | Формат | Тема | Подпись | Призыв к действию | Хэштеги»', prompts['calendar'])
        self.assertIn('«Задача | Срок | Статус»', prompts['tasks'])


class StyleEnumTest(unittest.TestCase):
    def test_no_instance_style_enum_access(self):
        root = HERE.parent.parent / 'AI_SMM_Work_Architecture_A75'
        source = (root / 'app.py').read_text(encoding='utf-8') if root.exists() else (HERE / 'app.py').read_text(encoding='utf-8')
        self.assertNotIn('self.style().SP_', source)
        self.assertIn('QStyle.StandardPixmap.SP_MediaPlay', source)


class LocalCompoundFallbackTest(unittest.TestCase):
    def _run(self, model):
        import agent_runtime
        import generic_text_review
        import production_pipeline
        import text_workflow
        from review_qualification import ReviewerQualificationUnavailable

        def no_reviewers(*a, **k):
            raise ReviewerQualificationUnavailable(
                'Не найдена независимая модель-рецензент с подтверждёнными контрольными решениями', [])
        draft = 'Стратегия на месяц.\n\n' + 'Рубрики, форматы и частота публикаций. ' * 5
        stages = []
        patches = [
            mock.patch.object(production_pipeline, 'run_document_task', no_reviewers),
            mock.patch.object(generic_text_review, 'select_reviewer_models', no_reviewers),
            mock.patch('compound_tasks.is_compound_request', lambda request: True),
            mock.patch.object(agent_runtime, 'route_text_intent', lambda *a, **k: {'action': 'write'}),
            mock.patch.object(agent_runtime, 'write_requested_artifact',
                              lambda *a, **k: {'action': 'write', 'instruction': 'x', 'answer': draft}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        result = text_workflow.run_text_task('Сделай короткую стратегию и контент-план на месяц', {}, model=model,
                                             progress=lambda event: stages.append(event.get('stage')))
        return result, stages

    def test_local_author_falls_back_to_unreviewed_single_document(self):
        result, stages = self._run('qwen3:8b')
        self.assertIn('compound_reviewers_unavailable_local_single', stages)
        self.assertTrue(result['unreviewed_local'])
        self.assertEqual(result['action'], 'write_blocked')

    def test_cloud_author_still_fails(self):
        with self.assertRaises(ValueError):
            self._run('anthropic/claude-sonnet-5-5')


if __name__ == '__main__':
    unittest.main()
