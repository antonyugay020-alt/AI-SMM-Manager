"""1.2 UI steps 2 and 3: short sidebar, one «Настройки» window, themes, home page."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Themes(unittest.TestCase):
    def test_three_themes_and_midnight_default(self):
        import themes
        self.assertEqual(set(themes.THEMES), {'graphite', 'light', 'midnight'})
        self.assertEqual(themes.DEFAULT_THEME, 'midnight')
        for key, p in themes.THEMES.items():
            qss = themes.stylesheet(key)
            self.assertIn(p.accent, qss)
            self.assertIn('QToolButton#viewButton:checked', qss)
            self.assertIn('QFrame#whatNext', qss)
        self.assertEqual(themes.palette('unknown').key, 'midnight')

    def test_light_bubbles_are_readable(self):
        import themes
        p = themes.THEMES['light']
        self.assertNotEqual(p.bubble_text, p.ai_bubble)
        self.assertEqual(p.bubble_text, '#1b2430')


class HomePage(unittest.TestCase):
    def test_counts_on_cards(self):
        import home_page as hp
        data = {'name': 'Аптека', 'projects': 2, 'documents': 3, 'by_kind': {'strategy': 1, 'calendar': 2},
                'tasks_open': 4}
        self.assertEqual(hp.card_text('strategy', 'Стратегии', 'Цели', data), 'Стратегии\n1 документ · Цели')
        self.assertEqual(hp.card_text('calendar', 'Контент-планы', 'Посты', data), 'Контент-планы\n2 документа · Посты')
        self.assertEqual(hp.card_text('plans', 'Планы', 'Этапы', data), 'Планы\nпока пусто · Этапы')
        self.assertEqual(hp.card_text('tasks', 'Задачи', 'Сроки', data), 'Задачи\n4 в работе · Сроки')
        self.assertEqual(hp.card_text('content', 'Обработка', 'Фото', data), 'Обработка\nФото')
        self.assertEqual([t for t, _ in hp.metric_cards(data)], ['Документы проекта', 'Задачи в работе', 'Всего проектов'])
        self.assertEqual(hp.metric_cards({'name': '', 'projects': 0}), [('Проектов', '0')])
        self.assertEqual(hp.documents_word(11), '11 документов')
        self.assertEqual(hp.documents_word(22), '22 документа')


WINDOW = textwrap.dedent(r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(150, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
import app as appmod
qapp = QApplication.instance() or QApplication([])
st = appmod.Studio(); st.resize(1500, 950); st.show()
def pump(n=8):
    for _ in range(n): qapp.processEvents(); time.sleep(0.01)
out = {'theme': st.theme_key}
out['old_buttons_hidden'] = [b.isVisible() for b in (st.components_button, st.engines_button, st.gpu_button)]
out['stop_hidden'] = not st.cancel_ai_button.isVisible()
out['settings_button'] = st.settings_button.isVisible()
out['project_menu'] = [a.text() for a in st.project_menu_button.menu().actions() if a.text()]
pid = st.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', '', appmod.now())
st.core.create_document(st._export_document_files, project_id=pid, document_id='d1', kind='strategy',
                        title='Стратегия', content='# Цели\n', created_at=appmod.now())
st.db.commit(); st.refresh_projects(pid); pump(); st.show_section('overview'); pump()
out['home_title'] = st.dashboard_title.text()
st.show_section('content'); pump()
out['content_moved_hidden'] = [b.isVisible() for b in (st.components_button, st.engines_button, st.gpu_button, st.cancel_ai_button)]
out['content_materials'] = st.assets.isVisible()
st.show_section('overview'); pump()
out['strategy_card'] = st.dashboard_cards['strategy'][0].text()
out['heading'] = st.heading.text()
from settings_window import SettingsDialog, PAGES
d = SettingsDialog(st)
out['pages'] = [d.pages.item(i).text() for i in range(d.pages.count())]
calls = []
st.check_gpu = lambda: calls.append('gpu')
st.configure_storage = lambda: calls.append('storage')
d2 = SettingsDialog(st)
d2.buttons['gpu'].click(); d2.buttons['storage'].click()
out['calls'] = calls
d2.theme_buttons['light'].setChecked(True); pump()
out['after_light'] = st.theme_key
import themes
out['saved'] = themes.saved_theme()
themes.save_theme('midnight')
st.close(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class RealWindow(unittest.TestCase):
    def test_sidebar_settings_and_home(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen', HOME=home,
                       XDG_CONFIG_HOME=home, AI_SMM_NO_WARMUP='1')
            proc = subprocess.run([sys.executable, '-c', WINDOW], cwd=str(HERE), env=env, capture_output=True,
                                  text=True, encoding='utf-8', errors='replace', timeout=200)
        line = [x for x in proc.stdout.splitlines() if x.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-3000:])
        out = json.loads(line[0][6:])
        self.assertEqual(out['theme'], 'midnight')
        self.assertEqual(out['old_buttons_hidden'], [False, False, False])
        self.assertTrue(out['stop_hidden'])
        self.assertTrue(out['settings_button'])
        self.assertIn('📂 Открыть папку проекта', out['project_menu'])
        self.assertEqual(out['home_title'], 'Аптека')
        self.assertEqual(out['content_moved_hidden'], [False, False, False, False])
        self.assertTrue(out['content_materials'])
        self.assertEqual(out['strategy_card'], 'Стратегии\n1 документ · Цели, аудитория, KPI')
        self.assertEqual(out['heading'], 'Главная')
        self.assertEqual(out['pages'], ['AI и ключи', 'Голос', 'Папки', 'Оформление', 'Диагностика', 'О программе'])
        self.assertEqual(out['calls'], ['gpu', 'storage'])
        self.assertEqual((out['after_light'], out['saved']), ('light', 'light'))


if __name__ == '__main__':
    unittest.main()
