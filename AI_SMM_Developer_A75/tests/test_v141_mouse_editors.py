"""1.4.1: the photo and video editors driven with real mouse events in the real window.

Owner, after 1.4: «файл никуда не перетаскивается и никак не обрабатывается». Until now the
self-test set editor values from code; here the mouse draws the crop frame, drags a caption,
paints with the brush and saves a version; on the video page files go from the project
library to the timeline, a clip edge is trimmed where two clips touch, clips are reordered and
a clip is cut from the right-click menu.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = r'''
import faulthandler, json, sys, time, subprocess, traceback
faulthandler.dump_traceback_later(220, exit=True)
from pathlib import Path
from PIL import Image
from PySide6.QtCore import Qt, QPoint, QPointF, QMimeData, QUrl
from PySide6.QtGui import QDropEvent, QDragEnterEvent, QDragMoveEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QInputDialog
errors = []
sys.excepthook = lambda t, v, tb: errors.append(''.join(traceback.format_exception(t, v, tb))[-700:])
QMessageBox.information = QMessageBox.warning = staticmethod(lambda *a, **k: errors.append('msg: ' + ' | '.join(map(str, a[1:3]))))
QInputDialog.getText = staticmethod(lambda *a, **k: ('Акция', True))
QInputDialog.getMultiLineText = staticmethod(lambda *a, **k: ('Акция', True))
import app as appmod, video_editor_ui
menus = []
def fake_popup(menu, pos):
    menus.append([a.text() for a in menu.actions()])
    for a in menu.actions():
        if a.text() == WANT[0]: a.trigger()
video_editor_ui.popup = fake_popup
WANT = ['']
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1600, 1000); studio.show()
def pump(sec=0.5):
    end = time.time() + sec
    while time.time() < end: qapp.processEvents(); time.sleep(0.02)
M = Path(sys.argv[1])
Image.new('RGB', (2400, 1800), (180, 120, 70)).save(M / 'IMG_1.jpg')
for i, color in enumerate(('red', 'blue')):
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', f'color=c={color}:size=640x360:rate=25',
                    '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '4', '-shortest', str(M / f'VID_{i}.mp4')], check=True)
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid); studio.show_section('content'); pump()
studio.import_asset_paths([str(M / 'IMG_1.jpg'), str(M / 'VID_0.mp4'), str(M / 'VID_1.mp4')], into_workspace=True); pump(1)
out = {'sources': len(studio.working_sources)}
# ---------- photo editor with the mouse
photo = [p for p in studio.working_sources if p.endswith('.jpg')][0]
studio.source_list.setCurrentRow(studio.working_sources.index(photo)); pump()
studio.process_photo_button.click(); pump(1.5)
d = studio.photo_tools_dialog
out['photo_dialog'] = d is not None and d.isVisible()
d.tabs.setCurrentWidget(d.manual.controls); pump(1.5)
c = d.manual.canvas
out['canvas_has_image'] = c.image is not None
_, rect = c.frame()
a = QPoint(int(rect.left() + rect.width() * 0.2), int(rect.top() + rect.height() * 0.2))
b = QPoint(int(rect.left() + rect.width() * 0.7), int(rect.top() + rect.height() * 0.8))
QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, a); QTest.mouseMove(c, QPoint(a.x() + 40, a.y() + 40)); QTest.mouseMove(c, b)
QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, b); pump(1)
out['crop_by_mouse'] = d.manual.m.crop
d.manual.add_text('Скидка'); pump(1.5)
box = list(c.boxes.values())[-1] if c.boxes else None
out['text_box'] = bool(box)
if box:
    v = c.to_view(box); start = QPoint(int(v.center().x()), int(v.center().y()))
    item = d.manual.m.texts[-1] if getattr(d.manual.m, 'texts', None) else None
    x0 = item.x if item else None
    QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(c, QPoint(start.x() + 30, start.y())); QTest.mouseMove(c, QPoint(start.x() + 60, start.y() + 20))
    QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, QPoint(start.x() + 60, start.y() + 20)); pump(1)
    out['text_moved'] = [x0, item.x if item else None]
d.manual.brush_button.setChecked(True); pump()
before = c.mask.copy() if c.mask is not None else None
QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, a); QTest.mouseMove(c, b); QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, b); pump()
out['brush_painted'] = before is not None and c.mask != before
d.manual.brush_button.setChecked(False); pump()
d.manual.bake(); pump(2)
saved_before = len(studio.result_versions)
for btn in d.findChildren(type(studio.process_photo_button)):
    if btn.isVisible() and 'Сохранить' in btn.text():
        out['save_button'] = btn.text(); btn.click(); break
pump(3)
out['results_after_save'] = [saved_before, len(studio.result_versions)]
d.close(); pump()
# ---------- video editor with the mouse
studio.montage_button.click(); pump(1)
out['video_page'] = studio.media_mode.currentIndex()
ed = studio.video_editor; tl = ed.timeline
lib = studio.video_media_list
vids = [lib.item(i) for i in range(lib.count()) if str(lib.item(i).data(Qt.UserRole)).endswith('.mp4')]
out['library_videos'] = len(vids)
def drop_on(widget, paths, pos):
    mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
    for ev in (QDragEnterEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier),
               QDragMoveEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier),
               QDropEvent(QPointF(pos), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)):
        qapp.sendEvent(widget, ev)
mime_paths = [str(v.data(Qt.UserRole)) for v in vids]
out['bin_mime_urls'] = len(lib.mimeData(vids).urls())
row_y = tl.row_top('main') + 20
drop_on(tl, mime_paths[:1], QPoint(tl.x_of(0) + 5, row_y)); pump(2)
drop_on(tl, mime_paths[1:2], QPoint(tl.x_of(10) + 5, row_y)); pump(2)
out['clips_after_drop'] = len(ed.project.clips)
if ed.project.clips:
    c0 = ed.project.clips[0]; d0 = c0.duration
    edge_x = int(tl.x_of(c0.duration)) - 2
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(edge_x, row_y))
    QTest.mouseMove(tl, QPoint(edge_x - 20, row_y)); QTest.mouseMove(tl, QPoint(edge_x - 80, row_y))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(edge_x - 80, row_y)); pump()
    out['trim_by_mouse'] = [round(d0, 2), round(ed.project.clips[0].duration, 2)]
if len(ed.project.clips) == 2:
    first = ed.project.clips[0].id
    sx = int(tl.x_of(ed.project.clip_starts()[1] + ed.project.clips[1].duration / 2))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(sx, row_y))
    QTest.mouseMove(tl, QPoint(sx - 20, row_y)); QTest.mouseMove(tl, QPoint(int(tl.x_of(0)) + 3, row_y))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(int(tl.x_of(0)) + 3, row_y)); pump()
    out['reordered'] = ed.project.clips[0].id != first
    WANT[0] = 'Разрезать здесь'
    n = len(ed.project.clips)
    QTest.mousePress(tl, Qt.RightButton, Qt.NoModifier, QPoint(int(tl.x_of(1.0)), row_y)); pump()
    out['split_by_menu'] = [n, len(ed.project.clips)]
    out['menu'] = menus[-1] if menus else None
out['errors'] = errors
print('RESULT' + json.dumps(out, ensure_ascii=False, default=str))
'''


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is needed for the video clips')
class EditorsWithTheMouse(unittest.TestCase):
    def test_photo_and_video_editors(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen', AI_SMM_DISABLE_KEYRING='1',
                       ANTHROPIC_API_KEY='', KIE_AI_API_KEY='', DEEPINFRA_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', SCRIPT, media], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=280)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertEqual(out['errors'], [])
        self.assertTrue(out['photo_dialog'] and out['canvas_has_image'])
        x0, y0, x1, y1 = out['crop_by_mouse']
        self.assertAlmostEqual(x0, 0.2, delta=0.03)
        self.assertAlmostEqual(y1, 0.8, delta=0.03)
        self.assertNotEqual(*out['text_moved'])
        self.assertTrue(out['brush_painted'])
        self.assertEqual(out['results_after_save'], [0, 1])
        self.assertEqual(out['video_page'], 1)
        self.assertEqual(out['library_videos'], 2)
        self.assertEqual(out['bin_mime_urls'], 2)
        self.assertEqual(out['clips_after_drop'], 2)
        before, after = out['trim_by_mouse']
        self.assertLess(after, before, 'the right edge of a clip with a neighbour could not be dragged')
        self.assertTrue(out['reordered'])
        self.assertEqual(out['split_by_menu'], [2, 3])


if __name__ == '__main__':
    unittest.main()
