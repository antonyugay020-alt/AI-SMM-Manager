"""1.4.1: the owner's screenshot after «удали проект» in the chat."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

SCRIPT = r'''
import faulthandler, json, sys
faulthandler.dump_traceback_later(150, exit=True)
from pathlib import Path
from PIL import Image
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)
import app as appmod
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.show()
def pump(n=8):
    for _ in range(n): qapp.processEvents()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid); pump()
folder = Path(sys.argv[1])
photo = folder / 'IMG_20221103_201155.jpg'
Image.new('RGB', (9000, 7000), (200, 120, 60)).save(photo, quality=60)   # 63 MP, like a phone
studio.show_section('content'); pump()
studio.import_asset_paths([str(photo)], select_new=True, into_workspace=True); pump()
out = {'buttons': studio.process_photo_button.isVisible() and studio.montage_button.isVisible(),
       'preview': not studio.source.image.pixmap().isNull(),
       'before': [len(studio.asset_paths), len(studio.working_sources)]}
studio._dialogue_applying = True                                    # as inside the chat turn
reply = studio.execute_project_control('project', [])
studio._dialogue_applying = False
pump()
out['status'] = reply.get('status')
out['after'] = [len(studio.asset_paths), len(studio.working_sources), studio.assets.count(),
                studio.source_list.count()]
out['source'] = studio.source.path
out['combo'] = studio.projects.count()
shown = []
QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a[1]))
studio.import_asset_paths([str(photo)], into_workspace=True)
out['no_project_notice'] = shown[:1]
pages = {}
for key in ('overview', 'strategy', 'library', 'content', 'publishing'):
    studio.show_section(key); pump()
    pages[key] = studio.section_stack.currentWidget() is studio.no_project_page
out['no_project_pages'] = pages
out['sidebar_materials_hidden'] = not studio.assets.isVisible()
studio.source.show_file(str(folder / 'нет такого.jpg'))
out['missing'] = studio.source.image.text()
print('RESULT' + json.dumps(out, ensure_ascii=False))
'''


class DeletedProjectLeavesNothing(unittest.TestCase):
    def test_view_is_cleared_and_preview_is_honest(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', SCRIPT, media], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=240)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertTrue(out['buttons'])
        self.assertTrue(out['preview'], 'a large phone photo has no preview')
        self.assertEqual(out['before'], [1, 1])
        self.assertEqual(out['status'], 'applied')
        self.assertEqual(out['after'], [0, 0, 0, 0])
        self.assertIsNone(out['source'])
        self.assertEqual(out['combo'], 0)
        self.assertIn('не найден', out['missing'])
        self.assertEqual(out['no_project_notice'], ['Нет проекта'])
        self.assertTrue(all(out['no_project_pages'].values()), out['no_project_pages'])
        self.assertTrue(out['sidebar_materials_hidden'])


if __name__ == '__main__':
    unittest.main()
