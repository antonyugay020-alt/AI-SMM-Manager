"""Version 1.2: manual photo editing (crop, rotate, light, captions, stickers, brush)."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import photo_manual as pm  # noqa: E402


def halves(w=600, h=400):
    """Left half red, right half blue: geometry is easy to check by colour."""
    im = Image.new('RGB', (w, h), (220, 30, 30))
    im.paste((30, 30, 220), (w // 2, 0, w, h))
    return im


class Geometry(unittest.TestCase):
    def test_rotate_flip_crop(self):
        im = halves()
        out = pm.apply(im, pm.Manual(rotate=90))
        self.assertEqual(out.size, (400, 600))
        self.assertGreater(out.getpixel((200, 50))[0], 150)        # left half went to the top
        out = pm.apply(im, pm.Manual(flip_h=True))
        self.assertGreater(out.getpixel((50, 200))[2], 150)        # blue is now on the left
        out = pm.apply(im, pm.Manual(crop=(0.0, 0.0, 0.5, 1.0)))
        self.assertEqual(out.size, (300, 400))
        self.assertGreater(out.getpixel((290, 200))[0], 150)       # only the red half is left

    def test_straighten_keeps_size_and_fills_corners(self):
        im = Image.new('RGB', (600, 400), (200, 200, 200))
        out = pm.apply(im, pm.Manual(straighten=10))
        self.assertEqual(out.size, (600, 400))
        self.assertGreater(min(out.getpixel((0, 0))), 150)         # no black corner

    def test_aspect_frames(self):
        crop = pm.aspect_crop((1200, 800), (4, 5))
        w, h = (crop[2] - crop[0]) * 1200, (crop[3] - crop[1]) * 800
        self.assertAlmostEqual(w / h, 0.8, places=3)
        self.assertAlmostEqual(h, 800, places=3)
        fitted = pm.fit_crop_to_aspect((0.1, 0.1, 0.9, 0.5), (1000, 1000), (1, 1))
        self.assertAlmostEqual((fitted[2] - fitted[0]), (fitted[3] - fitted[1]), places=6)
        with self.assertRaises(pm.ManualError):
            pm.crop_box((100, 100), (0.5, 0.5, 0.51, 0.51))


class Light(unittest.TestCase):
    def test_sliders_change_the_photo(self):
        im = Image.new('RGB', (200, 200), (100, 100, 100))
        self.assertGreater(pm.apply(im, pm.Manual(exposure=60)).getpixel((100, 100))[0], 130)
        self.assertGreater(pm.apply(im, pm.Manual(shadows=80)).getpixel((100, 100))[0], 110)
        vign = pm.apply(im, pm.Manual(vignette=100))
        self.assertLess(vign.getpixel((0, 0))[0], vign.getpixel((100, 100))[0] - 20)
        self.assertTrue(pm.Manual().is_neutral())


class Overlays(unittest.TestCase):
    def test_caption_and_sticker_inside_the_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            sticker = Path(folder) / 's.png'
            Image.new('RGBA', (50, 50), (0, 255, 0, 255)).save(sticker)
            m = pm.Manual(crop=(0.25, 0.0, 0.75, 1.0))
            caption = pm.PhotoText('Доставка лекарств за час по району', y=0.0, box=True)
            m.texts.append(caption)
            m.stickers.append(pm.Sticker(str(sticker), x=0.5, y=0.5, scale=0.2))
            out, area, boxes = pm.render(halves(800, 600), m)
            self.assertEqual(out.size, (400, 600))
            box = boxes[caption.id]
            self.assertGreaterEqual(box[1], 0)                      # dragged above: kept inside
            self.assertLessEqual(box[2], 400)
            self.assertEqual(out.getpixel((200, 300)), (0, 255, 0))  # sticker at the centre of the frame
            m.remove(caption.id)
            self.assertEqual(m.texts, [])

    def test_brush_changes_only_the_painted_place(self):
        im = Image.new('RGB', (300, 300), (100, 100, 100))
        mask = Image.new('L', (300, 300))
        mask.paste(255, (0, 0, 100, 100))
        out = pm.brush(im, mask, 'lighten', 100)
        self.assertGreater(out.getpixel((40, 40))[0], 130)
        self.assertEqual(out.getpixel((250, 250)), (100, 100, 100))
        with self.assertRaises(pm.ManualError):
            pm.brush(im, Image.new('L', (300, 300)), 'blur')


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, hashlib, json, sys, time
faulthandler.dump_traceback_later(150, exit=True)
from pathlib import Path
from PIL import Image
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QInputDialog
messages = []
QMessageBox.warning = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[1:]))
QInputDialog.getMultiLineText = staticmethod(lambda *a, **k: ('Скидка 20%', True))
import app as appmod
from test_v12_photo_editor import halves
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', '', appmod.now())
studio.refresh_projects(pid)
photo = Path(sys.argv[1]); halves(600, 400).save(photo)
digest = hashlib.sha256(photo.read_bytes()).hexdigest()
def pump(n=6):
    for _ in range(n):
        qapp.processEvents(); time.sleep(0.01)
out = {}
studio.show_section('content'); pump()
studio.source.show_file(str(photo))
studio.open_photo_tools(tab='manual'); pump(10)
d = studio.photo_tools_dialog
out['tab'] = d.tabs.tabText(d.tabs.currentIndex())
out['canvas_shown'] = d.stage.currentWidget() is d.manual.canvas
tab, canvas = d.manual, d.manual.canvas
# Draw a crop frame with the mouse over the left half.
scale, rect = canvas.frame()
p0 = QPoint(int(rect.left() + 10 * scale), int(rect.top() + 10 * scale))
p1 = QPoint(int(rect.left() + 290 * scale), int(rect.top() + 390 * scale))
QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, p0)
QTest.mouseMove(canvas, p0 + QPoint(20, 20)); QTest.mouseMove(canvas, p1)
QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, p1); pump()
out['crop'] = [round(v, 2) for v in (tab.m.crop or ())]
# Square aspect fits the frame.
tab.aspect.setCurrentText('1:1'); pump()
c = tab.m.crop
out['square'] = round((c[2] - c[0]) * 600 / ((c[3] - c[1]) * 400), 2)
# Caption added with the button and dragged down by mouse.
tab.add_text(); pump()
caption = tab.m.texts[0]
box = canvas.to_view(canvas.boxes[caption.id])
start = box.center().toPoint()
QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, start)
QTest.mouseMove(canvas, start + QPoint(0, 40)); QTest.mouseMove(canvas, start + QPoint(0, 80))
QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, start + QPoint(0, 80)); pump()
out['caption_y'] = round(caption.y, 2)
tab.sliders['exposure'].setValue(40); pump(10)
out['item_controls'] = tab.item_form.rowCount() > 0
# Save: one new version; the source stays as it was.
d.save_version(); pump()
saved = Path(studio.result_versions[0])
with Image.open(saved) as im:
    out['saved_size'] = list(im.size)
    out['saved_red'] = im.convert('RGB').getpixel((5, im.height - 5))[0]
out['source_unchanged'] = hashlib.sha256(photo.read_bytes()).hexdigest() == digest
# Bake, then the brush on the working copy; undo goes back.
tab.bake(); pump()
out['baked_neutral'] = tab.m.is_neutral() and len(d.undo) == 1
tab.brush_button.setChecked(True); pump()
scale, rect = canvas.frame()
a = QPoint(int(rect.left() + 20), int(rect.top() + 20)); b = QPoint(int(rect.left() + 120), int(rect.top() + 20))
QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, a); QTest.mouseMove(canvas, b)
QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, b); pump()
tab.brush_mode.setCurrentIndex(2); tab.apply_brush(); pump()
out['after_brush_undo'] = len(d.undo)
d.undo_step(); pump()
out['after_undo'] = len(d.undo)
out['messages'] = [list(map(str, m)) for m in messages]
d.reject(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class PhotoEditorWindow(unittest.TestCase):
    def test_manual_tab_in_the_real_window(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT, str(Path(media) / 'photo.png')],
                                  cwd=str(HERE), env=env, capture_output=True, text=True, encoding='utf-8',
                                  errors='replace', timeout=240)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertEqual(out['tab'], 'Ручная правка')
        self.assertTrue(out['canvas_shown'])
        self.assertAlmostEqual(out['crop'][0], 0.02, delta=0.03)
        self.assertAlmostEqual(out['crop'][2], 0.48, delta=0.03)
        self.assertAlmostEqual(out['square'], 1.0, places=1)
        self.assertGreater(out['caption_y'], 0.3)
        self.assertTrue(out['item_controls'])
        self.assertEqual(out['saved_size'][0], out['saved_size'][1])    # square frame saved
        self.assertGreater(out['saved_red'], 150)                       # from the red half
        self.assertTrue(out['source_unchanged'])
        self.assertTrue(out['baked_neutral'])
        self.assertEqual(out['after_brush_undo'], 2)
        self.assertEqual(out['after_undo'], 1)
        self.assertEqual(out['messages'], [])


if __name__ == '__main__':
    unittest.main()
