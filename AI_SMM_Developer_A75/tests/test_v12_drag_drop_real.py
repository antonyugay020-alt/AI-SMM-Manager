"""Mouse drag and drop in the real window, with real Qt drag events (not direct handler calls).

Each drag source builds its own mime data (QDrag is captured instead of starting an OS drag loop),
then the target widget receives DragEnter, DragMove and Drop exactly as Windows delivers them.
"""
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
faulthandler.dump_traceback_later(170, exit=True)
from PySide6.QtCore import Qt, QMimeData, QPoint, QPointF, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QMessageBox
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
warnings = []
QMessageBox.warning = staticmethod(lambda *a, **k: warnings.append(str(a[1:3])) or QMessageBox.StandardButton.Ok)
import app as appmod
from PIL import Image

captured = []
class FakeDrag:
    def __init__(self, source): self.source = source; self.mime = None
    def setMimeData(self, mime): self.mime = mime
    def setPixmap(self, *a): pass
    def setHotSpot(self, *a): pass
    def exec(self, *a, **k):
        captured.append(self.mime); return Qt.MoveAction
    exec_ = exec
appmod.QDrag = FakeDrag

qapp = QApplication.instance() or QApplication([])
st = appmod.Studio(); st.resize(1500, 950); st.show()
def pump(n=10):
    for _ in range(n): qapp.processEvents(); time.sleep(0.01)

def drop(widget, mime, ctrl=False, pos=None):
    """Deliver DragEnter → DragMove → Drop like the OS does; report whether each was accepted."""
    # Lists and scroll areas receive drags on their viewport, as Windows delivers them.
    if hasattr(widget, 'viewport') and widget.viewport() is not None:
        widget = widget.viewport()
    # Windows delivers a drag only to a widget that accepts drops; otherwise to the one behind it.
    if not widget.acceptDrops():
        return 'widget refuses drops'
    p = pos or QPoint(widget.width() // 2, widget.height() // 2)
    mods = Qt.ControlModifier if ctrl else Qt.NoModifier
    acts = Qt.CopyAction | Qt.MoveAction
    enter = QDragEnterEvent(p, acts, mime, Qt.LeftButton, mods); enter.setAccepted(False)
    QApplication.sendEvent(widget, enter)
    if not enter.isAccepted():
        return 'enter refused'
    move = QDragMoveEvent(p, acts, mime, Qt.LeftButton, mods); move.setAccepted(False)
    QApplication.sendEvent(widget, move)
    if not move.isAccepted():
        return 'move refused'
    ev = QDropEvent(QPointF(p), acts, mime, Qt.LeftButton, mods); ev.setAccepted(False)
    QApplication.sendEvent(widget, ev)
    pump()
    return 'ok' if ev.isAccepted() else 'drop refused'

def file_mime(*paths):
    m = QMimeData(); m.setUrls([QUrl.fromLocalFile(str(x)) for x in paths]); return m

out = {}
work = Path(sys.argv[1])
pics = []
for i, color in enumerate(('red', 'green', 'blue')):
    path = work / f'photo_{i}.png'
    Image.new('RGB', (320, 240), color).save(path)
    pics.append(path)

pid = st.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', '', appmod.now())
for doc, title in (('d1', 'Стратегия A'), ('d2', 'Стратегия B')):
    st.core.create_document(st._export_document_files, project_id=pid, document_id=doc, kind='strategy',
                            title=title, content='# Текст\n', created_at=appmod.now())
st.db.commit(); st.refresh_projects(pid); pump()
def kinds():
    return sorted((t, k) for _i, t, k, *_r in st.core.data.documents(pid))

# 1. Documents → another section (move), then Ctrl → copy.
st.show_section('strategy'); pump()
dl = st.document_list
for i in range(dl.count()):
    dl.item(i).setSelected(True)
captured.clear(); dl.startDrag(Qt.MoveAction)
out['doc_mime'] = bool(captured and captured[0] is not None)
out['doc_move'] = drop(st.nav_buttons['plans'], captured[0])
out['after_move'] = kinds()
st.show_section('plans'); pump()
dl.clearSelection(); dl.setCurrentRow(0); dl.item(0).setSelected(True)
captured.clear(); dl.startDrag(Qt.MoveAction)
out['doc_copy'] = drop(st.nav_buttons['analytics'], captured[0], ctrl=True)
out['after_copy'] = kinds()
out['home_refused'] = drop(st.nav_buttons['overview'], captured[0])

# 2. Files from Explorer → project materials.
before = len(st.asset_paths)
out['files_to_materials'] = drop(st.assets, file_mime(pics[0], pics[1]))
out['materials_added'] = len(st.asset_paths) - before

# 3. A material → the processing workspace (sources).
st.show_section('content'); pump()
st.assets.blockSignals(True); st.assets.setCurrentRow(1); st.assets.blockSignals(False)
captured.clear(); st.drag_project_asset(Qt.CopyAction)
out['asset_mime_urls'] = [Path(u.toLocalFile()).suffix for u in captured[0].urls()] if captured else []
src_before = st.source_list.count()
out['asset_to_sources'] = drop(st.source_list, captured[0])
out['sources_after'] = st.source_list.count() - src_before
out['file_to_reference'] = drop(st.reference, file_mime(pics[2]))
out['reference_set'] = bool(st.reference.path)

# 4. Video: media bin → timeline.
ed = st.video_editor
st.refresh_video_library() if hasattr(st, 'refresh_video_library') else None
pump()
bin_ = st.video_media_list
items = [bin_.item(i) for i in range(bin_.count())]
out['bin_items'] = len(items)
mime = bin_.mimeData(items[:2]) if items else file_mime(pics[0], pics[1])
clips_before = len(ed.project.clips)
tl = ed.timeline
y_main = tl.height() // 2
from video_editor_ui import ROWS, ROW_H, RULER_H
main_row = ROWS.index('main') if 'main' in ROWS else 0
y_main = RULER_H + ROW_H * main_row + ROW_H // 2
out['bin_to_timeline'] = drop(tl, mime, pos=QPoint(200, y_main))
out['timeline_clips'] = len(ed.project.clips) - clips_before
out['explorer_to_timeline'] = drop(tl, file_mime(pics[2]), pos=QPoint(200, y_main))
out['timeline_clips_total'] = len(ed.project.clips) - clips_before

# 5. Publications: Explorer → gallery, gallery → channel, channel → channel.
st.show_section('publishing'); pump()
gal = st.ready_media
g_before = gal.count()
out['files_to_gallery'] = drop(gal, file_mime(pics[0]))
pump(); st.refresh_publications(); pump()
out['gallery_added'] = gal.count() - g_before
if gal.count():
    gal.clearSelection(); gal.item(0).setSelected(True)
    captured.clear(); gal.startDrag(Qt.CopyAction)
    reels = st.pub_channel_lists['Лента']
    r_before = reels.count()
    out['unapproved_refused'] = drop(reels, captured[0])
    out['unapproved_message'] = warnings.pop() if warnings else ''
    st.approve_ready_media(); pump()            # the owner approves the file (context menu «✓ Одобрить»)
    gal.clearSelection(); gal.item(0).setSelected(True)
    captured.clear(); gal.startDrag(Qt.CopyAction)
    out['gallery_to_feed'] = drop(reels, captured[0])
    pump(); st.refresh_publications(); pump()
    out['feed_added_1'] = reels.count() - r_before
    if reels.count():
        reels.clearSelection(); reels.item(0).setSelected(True)
        captured.clear(); reels.startDrag(Qt.CopyAction)
        feed = st.pub_channel_lists['Истории']
        f_before = feed.count()
        out['feed_to_stories'] = drop(feed, captured[0])
        pump(); st.refresh_publications(); pump()
        out['stories_added'] = feed.count() - f_before
    gal.clearSelection(); gal.item(0).setSelected(True)
    captured.clear(); gal.startDrag(Qt.CopyAction)
    out['photo_to_reels'] = drop(st.pub_channel_lists['Reels'], captured[0])
    out['photo_to_reels_message'] = warnings.pop() if warnings else ''
out['warnings'] = warnings
st.close(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class DragDropRealWindow(unittest.TestCase):
    def test_every_mouse_drag_in_the_window(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as work:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen', HOME=home,
                       XDG_CONFIG_HOME=home, AI_SMM_NO_WARMUP='1')
            proc = subprocess.run([sys.executable, '-c', SCRIPT, work], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=220)
        line = [x for x in proc.stdout.splitlines() if x.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        print(json.dumps(out, ensure_ascii=False, indent=1))
        self.assertTrue(out['doc_mime'])
        self.assertEqual(out['doc_move'], 'ok')
        self.assertEqual(out['after_move'], [['Стратегия A', 'plans'], ['Стратегия B', 'plans']])
        self.assertEqual(out['doc_copy'], 'ok')
        self.assertEqual([k for _t, k in out['after_copy']].count('analytics'), 1)
        self.assertEqual(len(out['after_copy']), 3)
        self.assertNotEqual(out['home_refused'], 'ok')
        self.assertEqual((out['files_to_materials'], out['materials_added']), ('ok', 2))
        self.assertEqual(out['asset_mime_urls'], ['.png'])
        self.assertEqual(out['asset_to_sources'], 'ok')
        self.assertGreaterEqual(out['sources_after'], 1)
        self.assertEqual((out['file_to_reference'], out['reference_set']), ('ok', True))
        self.assertEqual(out['bin_to_timeline'], 'ok')
        self.assertEqual(out['timeline_clips'], min(2, out['bin_items']) or 2)
        self.assertEqual((out['explorer_to_timeline'], out['timeline_clips_total']), ('ok', out['timeline_clips'] + 1))
        self.assertEqual(out['warnings'], [])
        self.assertEqual((out['files_to_gallery'], out['gallery_added']), ('ok', 1))
        self.assertEqual(out['unapproved_refused'], 'drop refused')
        self.assertIn('Сначала одобрите файл', out['unapproved_message'])
        self.assertEqual((out['gallery_to_feed'], out['feed_added_1']), ('ok', 1))
        self.assertEqual((out['feed_to_stories'], out['stories_added']), ('ok', 1))
        self.assertIn('только видео', out['photo_to_reels_message'])


if __name__ == '__main__':
    unittest.main()
