"""1.3-rc3: a content plan written by weeks (one table per week) is read whole.

Owner run 1.3-rc2: the extended plan had weeks 1–3, only week 1 was read, so a week later
«Что дальше» said the plan had nothing ahead.
"""
import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_advisor as adv  # noqa: E402
import publication_posts as pp  # noqa: E402

PLAN = '''# Контент-план: продление на 2 недели

## Неделя 1

| Дата | Рубрика | Формат | Подпись |
|---|---|---|---|
| 29.12.2026 | Советы фармацевта | Reels | Как выбрать витамины зимой |
| 31.12.2026 | Доставка | Пост | Привезём за 2 часа |

## Неделя 2

| Дата | Рубрика | Формат | Подпись |
|---|---|---|---|
| 05.01.2027 | Знакомство с командой | Пост | Наши фармацевты |
| 07.01.2027 | Для семей | Reels | Хранение лекарств дома |

## Неделя 3

| Дата | Тема | Формат |
|---|---|---|
| 14.01.2027 | Вопрос недели | Пост |
'''

OLD = '''| Дата | Рубрика | Формат | Подпись |
|---|---|---|---|
| 29.12.2026 | Советы фармацевта | Reels | Как выбрать витамины зимой |
| 31.12.2026 | Доставка | Пост | Привезём за 2 часа |
'''


def plan_db():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE projects(id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE manager_documents(id TEXT, project_id TEXT, kind TEXT, title TEXT, content TEXT, '
               'created_at TEXT, updated_at TEXT)')
    db.execute("INSERT INTO projects VALUES('p1')")
    db.execute("INSERT INTO manager_documents VALUES('old','p1','calendar','План','" + OLD + "',"
               "'2026-12-28T10:00:00','2026-12-28T10:00:00')")
    db.execute("INSERT INTO manager_documents VALUES('new','p1','calendar','План','" + PLAN + "',"
               "'2026-12-28T12:00:00','2026-12-28T12:00:00')")
    db.execute("INSERT INTO manager_documents VALUES('s','p1','strategy','Стратегия','x',"
               "'2026-12-28T09:00:00','2026-12-28T09:00:00')")
    return db


class PlanByWeeks(unittest.TestCase):
    def test_every_week_is_read(self):
        posts = pp.read_posts('d', PLAN)
        self.assertEqual([p.day for p in posts], [date(2026, 12, 29), date(2026, 12, 31), date(2027, 1, 5),
                                                  date(2027, 1, 7), date(2027, 1, 14)])
        self.assertEqual([(p.table, p.row) for p in posts], [(0, 0), (0, 1), (1, 0), (1, 1), (2, 0)])
        self.assertEqual(posts[3].caption, 'Хранение лекарств дома')
        self.assertEqual(len({p.key for p in posts}), 5)

    def test_one_table_plan_keeps_its_keys(self):
        self.assertEqual([p.key for p in pp.read_posts('d', OLD)], ['d:29.12.2026#1', 'd:31.12.2026#1'])

    def test_hashtags_go_to_the_right_week(self):
        post = pp.read_posts('d', PLAN)[3]
        text = pp.set_hashtags(PLAN, post, ['#здоровьерядом'])
        again = pp.read_posts('d', text)
        self.assertEqual(again[3].hashtags, ['#здоровьерядом'])
        self.assertEqual(again[0].hashtags, [])
        self.assertIn('Неделя 3', text)

    def test_advice_a_week_later_sees_weeks_ahead_and_counts_repeats_once(self):
        db = plan_db()
        items = [a.text for a in adv.advice(db, 'p1', today=date(2027, 1, 4))]
        self.assertFalse(any('нет публикаций на будущее' in t for t in items), items)
        missed = [t for t in items if t.startswith('Пропущено')]
        self.assertTrue(missed and missed[0].startswith('Пропущено 2 '), items)
        later = [a.text for a in adv.advice(db, 'p1', today=date(2027, 1, 20))]
        self.assertTrue(any('нет публикаций на будущее' in t for t in later), later)


if __name__ == '__main__':
    unittest.main()


class CalendarView(unittest.TestCase):
    def test_calendar_shows_every_week(self):
        import document_model as dm
        posts = dm.content_posts(PLAN)
        self.assertEqual([p.day for p in posts], [date(2026, 12, 29), date(2026, 12, 31), date(2027, 1, 5),
                                                  date(2027, 1, 7), date(2027, 1, 14)])

    def test_a_kpi_table_after_the_plan_is_not_a_post(self):
        import document_model as dm
        text = OLD + '\n## KPI\n\n| Метрика | Дата замера | Цель |\n|---|---|---|\n| Охват | 31.01.2027 | 10 000 |\n'
        self.assertEqual(len(dm.content_posts(text)), 2)
