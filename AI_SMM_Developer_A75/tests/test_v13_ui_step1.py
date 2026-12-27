"""1.3 UI step 1: document views by choice, short toolbar, tidy chat and lists."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import document_toolbar as dt  # noqa: E402
import document_views as dv  # noqa: E402
import media_names as mn  # noqa: E402
import project_launch as L  # noqa: E402


class Helpers(unittest.TestCase):
    def test_short_titles(self):
        name = 'Аптека «Здоровье рядом» (автотест)'
        self.assertEqual(dt.short_title('Стратегия — ' + name, name), 'Стратегия')
        self.assertEqual(dt.short_title('План и схема - ' + name, name), 'План и схема')
        self.assertEqual(dt.short_title('Отчёт (' + name + ')', name), 'Отчёт')
        self.assertEqual(dt.short_title('Задания из разговора', name), 'Задания из разговора')
        self.assertEqual(dt.short_title(name, name), name)  # never empty

    def test_media_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            generated = Path(tmp, '0123456789abcdef0123456789abcdef.jpg')
            generated.write_bytes(b'x')
            own = Path(tmp, 'витрина.mp4')
            own.write_bytes(b'x')
            self.assertTrue(mn.friendly_name(generated).startswith('🖼 Фото · '))
            self.assertEqual(mn.friendly_name(own), 'витрина.mp4')
            self.assertEqual(mn.kind_label('a.mov'), '🎬 Видео')

    def test_launch_lines_are_short_in_history(self):
        message = L.build_steps(('calendar',), 'упор на доставку')[0].message
        self.assertTrue(L.chat_line(message).startswith('🚀 Запуск проекта: Контент-план'))
        self.assertEqual(L.chat_line('Привет'), 'Привет')

    def test_generic_views_follow_the_text(self):
        text = '# Цели\n\n## Охват\n\n## Продажи\n\n| Неделя | Охват |\n|---|---|\n| 1 | 100 |\n| 2 | 150 |\n'
        self.assertEqual(dv.views_for('plans', text), ['stages', 'gantt'])
        self.assertIn('mindmap', dv.all_views('plans', text))
        self.assertIn('charts', dv.all_views('plans', text))
        self.assertEqual(dv.all_views('strategy', ''), dv.views_for('strategy', ''))


WINDOW = textwrap.dedent(r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(150, exit=True)
from PySide6.QtWidgets import QApplication, QMessageBox, QInputDialog
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
import app as appmod, review_remarks as RR
qapp = QApplication.instance() or QApplication([])
st = appmod.Studio(); st.resize(1500, 950); st.show()
def pump(n=8):
    for _ in range(n): qapp.processEvents(); time.sleep(0.01)
pid = st.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', '', appmod.now())
text = '# Цели\n\n## Охват\n\n## Продажи\n\n| KPI | Цель | Факт |\n|---|---|---|\n| Охват | 50000 | 32000 |\n'
for doc, title, content in (('d1', 'Стратегия — Аптека', text), ('d2', 'Пустой', '')):
    st.core.create_document(st._export_document_files, project_id=pid, document_id=doc, kind='strategy',
                            title=title, content=content, created_at=appmod.now())
RR.record(st.db, pid, 'd1', ['Источник слишком общий.', 'Возраст стоит после точек.']); st.db.commit()
st.refresh_projects(pid); pump(); st.show_section('strategy'); pump()
out = {}
out['list'] = [st.document_list.item(i).text() for i in range(st.document_list.count())]
out['tooltip'] = st.document_list.item(out['list'].index('Стратегия')).toolTip()
st.document_list.setCurrentRow(st.document_ids.index('d1')); pump()
out['opened'] = st.document_views.tabText(st.document_views.currentIndex())
out['tabbar_hidden'] = st.document_views.tabBar().isHidden()
out['buttons'] = [b.accessibleName() for b in st.view_bar.buttons()]
out['bar_height'] = st.view_bar.height()
out['pick'] = st.view_bar.pick('Цели и KPI'); pump()
out['current'] = type(st.document_views.currentWidget()).__name__
out['checked'] = [b.accessibleName() for b in st.view_bar.buttons() if b.isChecked()]
st.view_bar.buttons()[1].click(); pump()
out['after_click'] = st.document_views.currentWidget() is st.document_editor
out['remarks'] = [st.remarks_bar.title.text(), st.remarks_bar.label.isVisible()]
st.remarks_bar.toggle.click(); pump()
out['remarks_open'] = st.remarks_bar.label.isVisible()
out['menu'] = [a.text() for a in st.document_more.rebuild().actions()]
QInputDialog.getText = staticmethod(lambda *a, **k: ('Стратегия 2', True))
[a for a in st.document_more.rebuild().actions() if a.text() == 'Переименовать'][0].trigger(); pump()
out['renamed'] = st.core.data.document(pid, 'd1')[1]
st.document_list.setCurrentRow(st.document_ids.index('d2')); pump()
out['empty_opens_text'] = st.document_views.currentWidget() is st.document_editor
st.ai_status.setText('Очень длинное состояние ' * 12); pump()
out['status_full'] = st.ai_status.text().count('Очень') == 12
out['status_tip'] = st.ai_status.toolTip().count('Очень') == 12
st._chat_display_override = '🚀 Запуск проекта, шаг 1 из 4: Стратегия'
out['header_ok'] = st.report_button.text() == 'Отчёт'
st.document_editor.document().setModified(False)
st.close(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class Window(unittest.TestCase):
    def test_document_page_in_the_real_window(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', WINDOW], cwd=str(HERE), env=env, capture_output=True,
                                  text=True, encoding='utf-8', errors='replace', timeout=200)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertIn('Стратегия', out['list'])
        self.assertEqual(out['tooltip'], 'Стратегия — Аптека')
        self.assertEqual(out['opened'], 'Документ')
        self.assertTrue(out['tabbar_hidden'])
        self.assertEqual(out['buttons'][:4], ['Документ', 'Текст', 'Блок-схема', 'Таблицы'])
        self.assertIn('Цели и KPI', out['buttons'])
        self.assertGreater(out['bar_height'], 20)
        self.assertTrue(out['pick'])
        self.assertEqual(out['current'], 'EditableTable')
        self.assertEqual(out['checked'], ['Цели и KPI'])
        self.assertTrue(out['after_click'])
        self.assertEqual(out['remarks'], ['⚠ Замечаний: 2', False])
        self.assertTrue(out['remarks_open'])
        for name in ('Экспорт PDF', 'В раздел…', 'Удалить', 'Переименовать'):
            self.assertIn(name, out['menu'])
        self.assertEqual(out['renamed'], 'Стратегия 2')
        self.assertTrue(out['empty_opens_text'])
        self.assertTrue(out['status_full'] and out['status_tip'])
        self.assertTrue(out['header_ok'])


if __name__ == '__main__':
    unittest.main()
