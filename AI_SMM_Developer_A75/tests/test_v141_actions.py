"""1.4.1: menus, drag and drop and action buttons of the real window, checked by what they change.

Found by driving every menu item, list value and drag target: a file from Explorer dropped on a
publication channel was refused; both «Сбросить»
buttons of the photo tools reset the settings without redrawing the photo (Qt's checked=False
landed in their ``update`` parameter); «Открыть расположение» raised when the file manager is
missing.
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
import json, sys, time, subprocess
from pathlib import Path
from uuid import uuid4
from PIL import Image
from PySide6.QtCore import Qt, QPoint, QPointF, QMimeData, QUrl, QTimer
from PySide6.QtGui import QDropEvent, QDragEnterEvent, QDragMoveEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QInputDialog, QDialog, QMenu, QPushButton
from PySide6.QtTest import QTest
LOG = []
for n in ('information', 'warning', 'critical'):
    setattr(QMessageBox, n, staticmethod(lambda *a, n=n, **k: LOG.append((n, ' | '.join(map(str, a[1:3])))) or QMessageBox.StandardButton.Ok))
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QInputDialog.getText = QInputDialog.getMultiLineText = staticmethod(lambda *a, **k: ('Новый текст', True))
QDialog.exec = lambda self, *a: LOG.append(('dialog', self.windowTitle())) or 0
import app as appmod
from mouse_actions_ui import DOC_MIME, encode_ids
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1600, 1000); studio.show()
def pump(s=0.4):
    e = time.time() + s
    while time.time() < e: qapp.processEvents(); time.sleep(0.02)
M = Path(sys.argv[1])
g = Image.new('RGB', (1200, 900)); g.paste((250, 40, 40), (0, 0, 600, 450)); g.paste((40, 40, 250), (600, 450, 1200, 900))
g.save(M / 'IMG_1.jpg'); Image.new('RGB', (800, 600), (60, 200, 60)).save(M / 'IMG_2.jpg')
subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=size=640x360:rate=25', '-t', '3',
                str(M / 'VID_1.mp4')], check=True)
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid); studio.show_section('content'); pump()
studio.import_asset_paths([str(M / 'IMG_1.jpg'), str(M / 'VID_1.mp4')], into_workspace=True); pump(1)
out = {}
def drop(target, mime, mod=Qt.NoModifier):
    w = target.viewport() if hasattr(target, 'viewport') else target
    p = QPoint(w.width() // 2, w.height() // 2)
    enter = QDragEnterEvent(p, Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, mod); qapp.sendEvent(w, enter)
    move = QDragMoveEvent(p, Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, mod); qapp.sendEvent(w, move)
    d = QDropEvent(QPointF(p), Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, mod); qapp.sendEvent(w, d); pump()
    return enter.isAccepted() or move.isAccepted(), d.isAccepted()
def pick(text):
    def tick():
        w = qapp.activePopupWidget()
        if isinstance(w, QMenu):
            for a in w.actions():
                if a.text().startswith(text):
                    w.setActiveAction(a); QTest.keyClick(w, Qt.Key_Return); return
            w.close()
    t = QTimer(); t.timeout.connect(tick); t.start(30); return t
def kind_of(i):
    row = studio.db.execute('SELECT kind FROM manager_documents WHERE id=?', (i,)).fetchone()
    return row[0] if row else None
def new_doc(kind):
    i = uuid4().hex
    studio.db.execute("INSERT INTO manager_documents(id,project_id,kind,title,content,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                      (i, pid, kind, 'Док ' + i[:4], '# Док\n\nТекст.', appmod.now(), appmod.now())); studio.db.commit(); return i
# documents: move and Ctrl-copy onto every section button
docs = {}
from document_kinds import KINDS
for dst in KINDS[1:]:
    i = new_doc('strategy'); studio.show_section('strategy'); pump()
    m = QMimeData(); m.setData(DOC_MIME, encode_ids([i])); drop(studio.nav_buttons[dst], m)
    j = new_doc('strategy'); studio.show_section('strategy'); pump()
    n0 = studio.db.execute('SELECT COUNT(*) FROM manager_documents WHERE project_id=?', (pid,)).fetchone()[0]
    m = QMimeData(); m.setData(DOC_MIME, encode_ids([j])); drop(studio.nav_buttons[dst], m, Qt.ControlModifier)
    n1 = studio.db.execute('SELECT COUNT(*) FROM manager_documents WHERE project_id=?', (pid,)).fetchone()[0]
    docs[dst] = [kind_of(i), kind_of(j), n1 - n0]
out['docs'] = docs
# a file dropped on «Результат» goes to the sources through the workspace
studio.show_section('content'); pump()
n = len(studio.working_sources)
m = QMimeData(); m.setUrls([QUrl.fromLocalFile(str(M / 'IMG_2.jpg'))])
drop(studio.result_list, m)
out['result_drop'] = [n, len(studio.working_sources), len(studio.result_versions)]
# photo tools: both «Сбросить» redraw the photo
photo = [p for p in studio.working_sources if p.endswith('.jpg')][0]
studio.source_list.setCurrentRow(studio.working_sources.index(photo)); pump()
d = studio.open_photo_tools('manual'); pump(1.5)
mt = d.manual
btn = {b.text(): b for b in mt.controls.findChildren(QPushButton)}
corner = lambda: mt.canvas.image.pixelColor(3, 3).name()
start = corner(); btn['Зеркально'].click(); btn['Вверх дном'].click(); pump(1.2); flipped = corner()
btn['Сбросить'].click(); pump(1.2)
out['manual_reset'] = [start, flipped, corner()]
d.tabs.setCurrentIndex(0); pump(1)
def preview(): return d.preview.pixmap().toImage().pixelColor(10, 10).name() if hasattr(d, 'preview') and d.preview.pixmap() else None
d.bright.setValue(80); pump(1.2); bright = preview()
[b for b in d.findChildren(QPushButton) if b.text() == 'Сбросить настройки цвета'][0].click(); pump(1.2)
out['color_reset'] = [bright, preview()]
# save a version so «Готовое» has a file
mt.add_text('Акция'); d.tabs.setCurrentWidget(mt.controls); pump(1)
[b for b in d.findChildren(QPushButton) if b.isVisible() and 'Сохранить версию' in b.text()][0].click(); pump(2)
d.close(); pump()
# «Готовое» menu: take back as a source
r = studio.ready_list; r.setCurrentRow(0); r.item(0).setSelected(True)
n = len(studio.working_sources); t = pick('↺ Взять')
r.customContextMenuRequested.emit(r.visualItemRect(r.item(0)).center()); pump(0.8); t.stop()
out['ready_to_sources'] = [n, len(studio.working_sources)]
# timeline right-click menu
studio.media_mode.setCurrentIndex(1); pump()
ed = studio.video_editor; tl = ed.timeline
ed.add_files([str(M / 'VID_1.mp4'), str(M / 'VID_1.mp4')]); pump(1.5)
ed.add_files([str(M / 'IMG_2.jpg')], row='overlays', at=0.5); pump(1)
ed.add_text(at=0.2, text='Скидка'); pump()
def rmenu(text, row, t_):
    t = pick(text); QTest.mousePress(tl, Qt.RightButton, Qt.NoModifier, QPoint(int(tl.x_of(t_)), tl.row_top(row) + 20)); pump(0.8); t.stop()
p = ed.project
seq = []
rmenu('Разрезать здесь', 'main', 1.0); seq.append(len(p.clips))
rmenu('Дублировать', 'main', 0.4); seq.append(len(p.clips))
rmenu('Удалить', 'main', 0.4); seq.append(len(p.clips))
rmenu('Ключевой кадр здесь', 'overlays', 0.7); seq.append(len(p.overlays[0].keyframes))
rmenu('Изменить текст', 'texts', 0.3); seq.append(p.texts[0].text)
rmenu('Добавить надпись', 'texts', 8.0); seq.append(len(p.texts))
out['timeline'] = seq
# publications: approve, gallery → channel, Explorer file → channel, open location
studio.show_section('publishing'); pump()
gl = studio.ready_media; gl.setCurrentRow(0); gl.item(0).setSelected(True); studio.approve_ready_media(); pump()
gl.setCurrentRow(0); gl.item(0).setSelected(True)
m = QMimeData(); m.setUrls([QUrl.fromLocalFile(gl.item(0).data(Qt.UserRole))])
out['gallery_to_feed'] = [drop(studio.pub_channel_lists['Лента'], m)[1], studio.pub_channel_lists['Лента'].count()]
n = gl.count(); LOG.clear()
m = QMimeData(); m.setUrls([QUrl.fromLocalFile(str(M / 'IMG_2.jpg'))])
drop(studio.pub_channel_lists['Лента'], m)
out['explorer_to_feed'] = [n, gl.count(), [x for x in LOG if x[0] != 'dialog'][:2]]
gl.setCurrentRow(0); LOG.clear()
try: studio.open_media_location(); out['open_location'] = 'ok'
except Exception as exc: out['open_location'] = repr(exc)
print('RESULT' + json.dumps(out, ensure_ascii=False))
'''


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is needed for the video clip')
class WindowActions(unittest.TestCase):
    def test_menus_drags_and_buttons(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen', AI_SMM_DISABLE_KEYRING='1',
                       ANTHROPIC_API_KEY='', KIE_AI_API_KEY='', DEEPINFRA_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', SCRIPT, media], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=280)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        for dst, (moved, copied, added) in out['docs'].items():
            self.assertEqual(moved, dst, 'document not moved to ' + dst)
            self.assertEqual((copied, added), ('strategy', 1), 'Ctrl-copy to ' + dst)
        n, sources, results = out['result_drop']
        self.assertEqual((sources, results), (n + 1, 0), 'a file dropped on «Результат» was lost')
        start, flipped, after = out['manual_reset']
        self.assertNotEqual(start, flipped)
        self.assertEqual(after, start, '«Сбросить» did not redraw the photo')
        bright, after = out['color_reset']
        self.assertNotEqual(bright, after, '«Сбросить настройки цвета» did not redraw the photo')
        self.assertEqual(out['ready_to_sources'][1], out['ready_to_sources'][0] + 1)
        self.assertEqual(out['timeline'], [3, 4, 3, 1, 'Новый текст', 2])
        self.assertEqual(out['gallery_to_feed'], [True, 1])
        n, after, messages = out['explorer_to_feed']
        self.assertEqual(after, n + 1, 'a file from Explorer dropped on a channel did not reach the ready materials')
        self.assertTrue(messages and 'одобрите' in messages[0][1], messages)
        self.assertEqual(out['open_location'], 'ok')


if __name__ == '__main__':
    unittest.main()
