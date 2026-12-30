"""1.4.1: the program's own messages are visible again, and small fixes found by clicking every
button of the real window in three states (no project, empty project, project with files)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SCRIPT = r'''
import json, sys, time
from PySide6.QtWidgets import QApplication, QMessageBox
shown = []
QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a[1]))
import app as appmod
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1500, 950); studio.show()
def pump(s=0.4):
    e = time.time() + s
    while time.time() < e: qapp.processEvents(); time.sleep(0.02)
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid); studio.show_section('content'); pump()
out = {}
studio.start_batch(); pump()
out['batch_hint_in_chat'] = 'Выделите исходные фотографии' in studio.chat.toPlainText()
out['batch_hint_in_status'] = studio.statusBar().currentMessage()
studio.process_photo_button.click(); pump()
out['photo_popup'] = shown[-1:] 
studio.remove_workspace_sources(); pump()
out['remove_hint'] = 'Выделите файлы в «Исходниках»' in studio.chat.toPlainText()
studio.add_video_timeline_items(); pump()
out['timeline_hint'] = 'ещё нет видео' in studio.chat.toPlainText()
studio.show_section('publishing'); pump()
studio.set_block_publication(); pump()
out['publication_hint'] = 'Выберите публикацию' in studio.chat.toPlainText()
out['count_label'] = studio.source_count.text()
print('RESULT' + json.dumps(out, ensure_ascii=False))
'''


class ProgramMessagesAreVisible(unittest.TestCase):
    def test_hints_reach_the_owner(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen', AI_SMM_DISABLE_KEYRING='1',
                       ANTHROPIC_API_KEY='', KIE_AI_API_KEY='', DEEPINFRA_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', SCRIPT], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=240)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertTrue(out['batch_hint_in_chat'], 'system hints went only to the hidden log')
        self.assertIn('Выделите исходные фотографии', out['batch_hint_in_status'])
        self.assertEqual(out['photo_popup'], ['Обработка фото'])
        self.assertTrue(out['remove_hint'])
        self.assertTrue(out['timeline_hint'])
        self.assertTrue(out['publication_hint'])
        self.assertEqual(out['count_label'], '0 файлов')


class FlowchartBoxText(unittest.TestCase):
    def test_table_becomes_rows(self):
        from flow_text import readable_body
        body = '| Цель | KPI | Срок | |---|---|---| | Охват | 10 000 | март | | Заказы | 200 | апрель |'
        self.assertEqual(readable_body(body), 'Охват · 10 000 · март\nЗаказы · 200 · апрель')
        self.assertEqual(readable_body('Обычный текст раздела'), 'Обычный текст раздела')

    def test_files_count(self):
        from media_names import files_count
        self.assertEqual([files_count(n) for n in (1, 2, 5, 11, 21, 24)],
                         ['1 файл', '2 файла', '5 файлов', '11 файлов', '21 файл', '24 файла'])


if __name__ == '__main__':
    unittest.main()
