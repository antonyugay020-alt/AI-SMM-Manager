"""Stage 6: document views (decision Q25).

Every view is read from the Markdown text of the document, and edits made in
a view (table cell, task board) are written back into the same text.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import date
from pathlib import Path

import document_model as dm

HERE = Path(__file__).resolve().parent

STRATEGY = '''# Стратегия аптеки
## Цели
- Узнаваемость в районе
  - Охват 50 000 в месяц
- Рост повторных покупок
## Аудитория
- Мамы 25–40
- Пенсионеры

| KPI | Цель | Факт |
|---|---|---|
| Охват | 50000 | 32000 |
| ER, % | 4,5 | 3,1 |
'''

PLAN = '''# План запуска
| Этап | Период | Ответственный |
|---|---|---|
| Аудит | 01.12.2026–05.12.2026 | SMM |
| Съёмка | 06.12–12.12 | Фотограф |
'''

CALENDAR = '''| Дата | Формат | Тема | Подпись | Хэштеги |
|---|---|---|---|---|
| 21.12.2026 | Reels | Витамины зимой | Три шага от фармацевта. | #аптека |
| 23.12.2026 | Карусель | Аптечка в дорогу | Список в поездку. | |

## Раскадровка Reels
| Кадр | План | Что в кадре | Текст | Длит. |
|---|---|---|---|---|
| 1 | Общий | Фармацевт у полки | Зима — время витаминов | 3 с |
| 2 | Крупный | Упаковка в руках | Три шага | 4 с |
'''

TASKS_TABLE = '''| Задача | Статус | Срок |
|---|---|---|
| Снять Reels | в процессе, делаем | 20.12.2026 |
| Согласовать план | done | 15.12.2026 |
| Написать подписи | | 22.12.2026 |
'''

TASKS_LIST = '''# Задачи
- [ ] Снять Reels (до 20.12.2026)
- [x] Согласовать план
- [ ] Написать подписи (в работе)
'''


class OutlineTests(unittest.TestCase):
    def test_headings_and_nested_bullets_form_a_tree(self):
        root = dm.outline(STRATEGY, 'Стратегия')
        self.assertEqual(root.text, 'Стратегия аптеки')
        self.assertEqual([c.text for c in root.children], ['Цели', 'Аудитория'])
        goals = root.children[0]
        self.assertEqual([c.text for c in goals.children], ['Узнаваемость в районе', 'Рост повторных покупок'])
        self.assertEqual(goals.children[0].children[0].text, 'Охват 50 000 в месяц')

    def test_plain_text_gives_empty_map(self):
        self.assertEqual(dm.outline('просто текст', 'Документ').children, [])


class TableTests(unittest.TestCase):
    def test_kpi_table_and_round_trip(self):
        table = dm.kpi_table(STRATEGY)
        self.assertEqual(table.header, ['KPI', 'Цель', 'Факт'])
        rows = [list(r) for r in table.rows]
        rows[0][2] = '35000'
        text = dm.replace_table(STRATEGY, table, table.header, rows)
        self.assertIn('| Охват | 50000 | 35000 |', text)
        self.assertTrue(text.startswith('# Стратегия аптеки'))
        self.assertEqual(dm.kpi_table(text).rows[1], ['ER, %', '4,5', '3,1'])

    def test_pipe_in_cell_is_escaped(self):
        table = dm.kpi_table(STRATEGY)
        text = dm.replace_table(STRATEGY, table, table.header, [['A|B', '1', '2']])
        self.assertEqual(dm.kpi_table(text).rows[0][0], 'A|B')


class DateTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(dm.parse_date('21.12.2026'), date(2026, 12, 21))
        self.assertEqual(dm.parse_date('2026-12-21'), date(2026, 12, 21))
        self.assertEqual(dm.parse_date('5 мая', 2027), date(2027, 5, 5))
        self.assertIsNone(dm.parse_date('скоро'))
        self.assertIsNone(dm.parse_date('31.02.2026'))
        self.assertEqual(dm.parse_range('01.12–05.12', 2026), (date(2026, 12, 1), date(2026, 12, 5)))


class KindReadingTests(unittest.TestCase):
    def test_gantt_from_period_column(self):
        bars = dm.gantt(PLAN)
        self.assertEqual([b.name for b in bars], ['Аудит', 'Съёмка'])
        self.assertEqual((bars[0].start, bars[0].end), (date(2026, 12, 1), date(2026, 12, 5)))

    def test_content_posts_and_weeks(self):
        posts = dm.content_posts(CALENDAR)
        self.assertEqual([p.format for p in posts], ['Reels', 'Карусель'])
        self.assertEqual(posts[0].extra, {'Хэштеги': '#аптека'})
        weeks = dm.calendar_weeks(posts)
        self.assertEqual(weeks[0][0], date(2026, 12, 21))  # Monday
        self.assertTrue(all(len(w) == 7 for w in weeks))

    def test_storyboard_frames(self):
        frames = dm.storyboard(CALENDAR)
        self.assertEqual([(f.number, f.shot, f.duration) for f in frames], [('1', 'Общий', '3 с'), ('2', 'Крупный', '4 с')])

    def test_task_table_statuses_and_write_back(self):
        items = dm.tasks(TASKS_TABLE)
        self.assertEqual([i.status for i in items], ['В работе', 'Готово', 'К работе'])
        text = dm.set_task_status(TASKS_TABLE, items[2], 'Готово')
        self.assertIn('| Написать подписи | Готово | 22.12.2026 |', text)
        self.assertEqual([i.status for i in dm.tasks(text)], ['В работе', 'Готово', 'Готово'])

    def test_task_checklist_and_write_back(self):
        items = dm.tasks(TASKS_LIST)
        self.assertEqual([(i.title, i.status) for i in items],
                         [('Снять Reels', 'К работе'), ('Согласовать план', 'Готово'), ('Написать подписи', 'В работе')])
        self.assertEqual(items[0].due, date(2026, 12, 20))
        text = dm.set_task_status(TASKS_LIST, items[0], 'В работе')
        self.assertIn('- [ ] Снять Reels (до 20.12.2026) (в работе)', text)
        text = dm.set_task_status(text, dm.tasks(text)[2], 'Готово')
        self.assertIn('- [x] Написать подписи', text)
        self.assertNotIn('подписи (в работе)', text)

    def test_unknown_status_is_refused(self):
        with self.assertRaises(ValueError):
            dm.set_task_status(TASKS_TABLE, dm.tasks(TASKS_TABLE)[0], 'Отменено')

    def test_charts_only_numeric_columns(self):
        series = dm.chart_series(STRATEGY)
        self.assertEqual([s.title for s in series], ['Цель по столбцу «KPI»', 'Факт по столбцу «KPI»'])
        self.assertEqual(series[1].values, [32000, 3.1])


class ViewSelectionTests(unittest.TestCase):
    def test_views_per_kind(self):
        import document_views as dv
        self.assertEqual(dv.views_for('strategy', STRATEGY), ['mindmap', 'kpi', 'charts'])
        self.assertEqual(dv.views_for('plans', PLAN), ['stages', 'gantt'])
        self.assertEqual(dv.views_for('calendar', CALENDAR), ['calendar', 'grid', 'posts', 'storyboard'])
        self.assertEqual(dv.views_for('tasks', TASKS_LIST), ['board', 'deadlines'])
        self.assertEqual(dv.views_for('analytics', ''), ['charts'])
        self.assertEqual(dv.views_for('unknown', ''), [])


class ExcelValueTests(unittest.TestCase):
    def test_only_plain_numbers_become_numbers(self):
        import document_views as dv
        self.assertEqual(dv._excel_value('50 000'), 50000)
        self.assertEqual(dv._excel_value('4,5'), 4.5)
        for text in ('12%', '+7 999 123-45-67', '21.12.2026', '=SUM(A1)', 'Охват'):
            self.assertEqual(dv._excel_value(text), text)


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, sys
faulthandler.dump_traceback_later(150, exit=True)
from pathlib import Path
from uuid import uuid4
from PySide6.QtWidgets import QApplication, QTableWidget
import app as appmod
import document_model as dm
import document_views as dv
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid)
noop = lambda *a, **k: None
docs = json.loads(sys.argv[1])
ids = {}
for kind, (title, content) in docs.items():
    ids[kind] = uuid4().hex
    studio.core.create_document(noop, project_id=pid, document_id=ids[kind], kind=kind, title=title,
                                content=content, created_at=appmod.now())
def pump():
    for _ in range(6):
        qapp.processEvents()
def open_doc(kind):
    studio.show_section(kind)
    studio.document_list.setCurrentRow(studio.document_ids.index(ids[kind]))
    pump()
tabs = studio.document_views
out = {'tabs': {}, 'widgets': {}}
for kind in docs:
    open_doc(kind)
    out['tabs'][kind] = [tabs.tabText(i) for i in range(4, tabs.count())]
    for i in range(4, tabs.count()):
        tabs.setCurrentIndex(i); pump()
        out['widgets'][tabs.tabText(i)] = type(tabs.currentWidget()).__name__
# table edit writes back
open_doc('strategy')
tabs.setCurrentIndex(out['tabs']['strategy'].index('Цели и KPI') + 4); pump()
table = tabs.currentWidget()
table.item(0, 2).setText('35000'); pump()
out['kpi_text'] = studio.document_editor.toPlainText()
export = Path(sys.argv[2])
dv.export_table_xlsx(table, export / 'kpi.xlsx', 'Цели и KPI')
tabs.setCurrentIndex(out['tabs']['strategy'].index('Ментальная карта') + 4); pump()
dv.export_widget(tabs.currentWidget(), export / 'map.pdf')
dv.export_widget(tabs.currentWidget(), export / 'map.png')
# board move writes back and re-renders
open_doc('tasks')
tabs.setCurrentIndex(4); pump()
board = tabs.currentWidget()
board.move(dm.tasks(studio.document_editor.toPlainText())[0], 'Готово'); pump()
out['board_text'] = studio.document_editor.toPlainText()
out['board_after'] = type(tabs.currentWidget()).__name__
# typing in the editor refreshes the views (debounced)
open_doc('plans')
studio.document_editor.setPlainText('без таблиц'); pump()
studio.kind_views._timer.timeout.emit(); pump()
out['plans_after_edit'] = [tabs.tabText(i) for i in range(4, tabs.count())]
tabs.setCurrentIndex(5); pump()
out['gantt_empty'] = type(tabs.currentWidget()).__name__
studio.document_editor.document().setModified(False)
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class StudioViewsTests(unittest.TestCase):
    def test_real_window_tabs_write_back_and_export(self):
        docs = {'strategy': ['Стратегия аптеки', STRATEGY], 'plans': ['План запуска', PLAN],
                'calendar': ['Контент-план', CALENDAR], 'tasks': ['Задачи', TASKS_TABLE],
                'analytics': ['Отчёт', '| Неделя | Охват |\n|---|---|\n| 1 | 5200 |\n| 2 | 6100 |\n']}
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as export:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT, json.dumps(docs, ensure_ascii=False), export],
                                  cwd=str(HERE), env=env, capture_output=True, text=True, timeout=240)
            line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
            self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
            out = json.loads(line[0][6:])
            files = {p.name: p.stat().st_size for p in Path(export).iterdir()}
            from openpyxl import load_workbook
            sheet = load_workbook(Path(export) / 'kpi.xlsx').active
            cells = [[c.value for c in row] for row in sheet.iter_rows()]
        self.assertEqual(out['tabs'], {
            'strategy': ['Ментальная карта', 'Цели и KPI', 'Графики'],
            'plans': ['Таблица этапов', 'Диаграмма Ганта'],
            'calendar': ['Календарь', 'Сетка постов', 'Таблица постов', 'Раскадровка'],
            # 1.3: tasks with dates also get the timeline (generic views after the kind's own).
            'tasks': ['Доска задач', 'Календарь сроков', 'Диаграмма Ганта'],
            'analytics': ['Графики']})
        widgets = out['widgets']
        self.assertEqual(widgets['Доска задач'], 'TaskBoard')
        self.assertEqual(widgets['Цели и KPI'], 'EditableTable')
        self.assertEqual(widgets['Диаграмма Ганта'], '_GraphicsView')
        self.assertEqual(widgets['Календарь'], 'QTableWidget')
        self.assertEqual(widgets['Раскадровка'], 'QScrollArea')
        self.assertIn('| Охват | 50000 | 35000 |', out['kpi_text'])
        self.assertIn('| Снять Reels | Готово | 20.12.2026 |', out['board_text'])
        self.assertEqual(out['board_after'], 'TaskBoard')
        self.assertEqual(out['plans_after_edit'], ['Таблица этапов', 'Диаграмма Ганта'])
        self.assertEqual(out['gantt_empty'], 'QLabel')
        self.assertGreater(files['map.pdf'], 1000)
        self.assertGreater(files['map.png'], 1000)
        self.assertEqual(cells[0], ['KPI', 'Цель', 'Факт'])
        self.assertEqual(cells[1], ['Охват', 50000, 35000])


if __name__ == '__main__':
    unittest.main()
