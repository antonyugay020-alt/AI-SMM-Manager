"""«Готовое» in the sidebar: mirrors the processing results and drags them on, in the real window."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

SCRIPT = textwrap.dedent(r'''
import faulthandler, json, sys, time
from pathlib import Path
faulthandler.dump_traceback_later(150, exit=True)
from PySide6.QtCore import Qt, QPoint, QPointF
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
warnings = []
QMessageBox.warning = staticmethod(lambda *a, **k: warnings.append(str(a[1:3])) or QMessageBox.StandardButton.Ok)
import app as appmod
import sidebar_ready
from PIL import Image
captured = []
class FakeDrag:
    def __init__(self, source): pass
    def setMimeData(self, mime): captured.append(mime)
    def exec(self, *a, **k): return Qt.CopyAction
sidebar_ready.QDrag = FakeDrag
qapp = QApplication.instance() or QApplication([])
st = appmod.Studio(); st.resize(1500, 950); st.show()
def pump(n=10):
    for _ in range(n): qapp.processEvents(); time.sleep(0.01)
def drop(widget, mime):
    if hasattr(widget, 'viewport'): widget = widget.viewport()
    if not widget.acceptDrops(): return 'widget refuses drops'
    p = QPoint(widget.width() // 2, widget.height() // 2); a = Qt.CopyAction | Qt.MoveAction
    for E in (QDragEnterEvent, QDragMoveEvent):
        e = E(p, a, mime, Qt.LeftButton, Qt.NoModifier); e.setAccepted(False); QApplication.sendEvent(widget, e)
        if not e.isAccepted(): return E.__name__ + ' refused'
    e = QDropEvent(QPointF(p), a, mime, Qt.LeftButton, Qt.NoModifier); e.setAccepted(False)
    QApplication.sendEvent(widget, e); pump()
    return 'ok' if e.isAccepted() else 'drop refused'
out = {}
pid = st.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', '', appmod.now())
st.refresh_projects(pid); pump()
out['hidden_on_home'] = st.ready_list.isVisible()
st.show_section('content'); pump()
out['shown_on_content'] = [st.ready_header.isVisible(), st.ready_list.isVisible()]
out['empty'] = [st.ready_list.count(), st.ready_header.text()]
work = Path(sys.argv[1])
made = []
from uuid import uuid4
for i, c in enumerate(('red', 'blue')):
    p = work / f'итог_{i}.png'; Image.new('RGB', (200, 150), c).save(p)
    saved = str(st.core.import_result_file(pid, p, item_id=uuid4().hex).final_path)   # as a finished job saves it
    made.append(saved); st.add_result_version(saved); pump(5)
pump()
out['after_two'] = [st.ready_list.count(), st.ready_header.text(), st.ready_list.item(0).data(Qt.UserRole) == made[1]]
# Drag two results onto the sources of the processing page.
for i in range(st.ready_list.count()): st.ready_list.item(i).setSelected(True)
captured.clear(); st.ready_list.startDrag(Qt.CopyAction)
out['mime_files'] = sorted(Path(u.toLocalFile()).suffix for u in captured[0].urls()); import os
same = lambda x: os.path.normcase(os.path.normpath(x))   # Qt gives C:/..., Windows paths use backslashes
out['mime_same'] = sorted(same(u.toLocalFile()) for u in captured[0].urls()) == sorted(same(x) for x in made)
src_before = len(st.working_sources)
out['to_sources'] = drop(st.source_list, captured[0])
out['sources_added'] = len(st.working_sources) - src_before
# Same drag onto the video timeline.
clips = len(st.video_editor.project.clips)
from video_editor_ui import ROWS, ROW_H, RULER_H
tl = st.video_editor.timeline
y = RULER_H + ROW_H * (ROWS.index('main') if 'main' in ROWS else 0) + ROW_H // 2
p = QPoint(200, y); a = Qt.CopyAction
for E in (QDragEnterEvent, QDragMoveEvent):
    e = E(p, a, captured[0], Qt.LeftButton, Qt.NoModifier); QApplication.sendEvent(tl, e)
QApplication.sendEvent(tl, QDropEvent(QPointF(p), a, captured[0], Qt.LeftButton, Qt.NoModifier)); pump()
out['timeline_added'] = len(st.video_editor.project.clips) - clips
# Menu action: back into processing as a source; then the project switch empties the list.
st.ready_list.clearSelection(); st.ready_list.setCurrentRow(1); st.ready_list.item(1).setSelected(True)
st.working_sources.clear(); st.ready_list.to_sources(); pump()
out['menu_to_sources'] = [same(x) == same(made[0]) for x in st.working_sources]
st.ready_list.go_to_publications(); pump()
out['went_to'] = st.active_section
pid2 = st.core.projects.create(appmod.storage_base(), 'Кафе', 'Кафе', '', appmod.now())
st.refresh_projects(pid2); pump(); st.show_section('content'); pump()
out['other_project'] = [st.ready_list.count(), st.ready_header.text()]
out['warnings'] = warnings
st.close(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class SidebarReady(unittest.TestCase):
    def test_ready_block_in_the_real_window(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as work:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen', HOME=home,
                       XDG_CONFIG_HOME=home, AI_SMM_NO_WARMUP='1')
            proc = subprocess.run([sys.executable, '-c', SCRIPT, work], cwd=str(HERE), env=env, capture_output=True,
                                  text=True, encoding='utf-8', errors='replace', timeout=200)
        line = [x for x in proc.stdout.splitlines() if x.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        print(json.dumps(out, ensure_ascii=False))
        self.assertFalse(out['hidden_on_home'])
        self.assertEqual(out['shown_on_content'], [True, True])
        self.assertEqual(out['empty'], [0, 'ГОТОВОЕ'])
        self.assertEqual(out['after_two'], [2, 'ГОТОВОЕ · 2', True])
        self.assertEqual(out['mime_files'], ['.png', '.png'])
        self.assertTrue(out['mime_same'])
        self.assertEqual((out['to_sources'], out['sources_added']), ('ok', 2))
        self.assertEqual(out['timeline_added'], 2)
        self.assertEqual(out['menu_to_sources'], [True])
        self.assertEqual(out['went_to'], 'publishing')
        self.assertEqual(out['other_project'], [0, 'ГОТОВОЕ'])
        self.assertEqual(out['warnings'], [])


if __name__ == '__main__':
    unittest.main()
