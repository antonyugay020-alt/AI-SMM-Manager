"""Stage 7: photo tools (decision Q18).

Local colour by reference, adjustments, LUT, object removal (LaMa with a fake
ONNX session here), the Kie edit flow with a fake client, the chat routing,
and the real window saving a new version without touching the source.
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import photo_tools as pt

HERE = Path(__file__).resolve().parent


def gradient(w=120, h=90, tint=(0, 0, 0)):
    xs, ys = np.meshgrid(np.linspace(20, 235, w), np.linspace(20, 235, h))
    arr = np.stack([xs, ys, (xs + ys) / 2], axis=-1) + np.array(tint)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


class ColourTests(unittest.TestCase):
    def test_lab_round_trip(self):
        rgb = np.random.default_rng(1).integers(0, 256, (50, 3))
        back = pt.lab_to_rgb(pt.rgb_to_lab(rgb))
        self.assertLessEqual(np.abs(back.astype(int) - rgb).max(), 1)

    def test_transfer_moves_towards_reference_by_strength(self):
        src = gradient()
        ref = gradient(tint=(60, 10, -40))
        mean = lambda im: np.asarray(im, dtype=float).reshape(-1, 3).mean(0)
        none = pt.color_transfer(src, ref, 0.0)
        half = pt.color_transfer(src, ref, 0.5)
        full = pt.color_transfer(src, ref, 1.0)
        self.assertLessEqual(np.abs(mean(none) - mean(src)).max(), 1.0)
        d_half = np.abs(mean(half) - mean(ref)).sum()
        d_full = np.abs(mean(full) - mean(ref)).sum()
        self.assertLess(d_full, d_half)
        self.assertLess(d_half, np.abs(mean(src) - mean(ref)).sum())
        self.assertEqual(full.size, src.size)

    def test_keep_brightness(self):
        src = gradient()
        ref = Image.new('RGB', (10, 10), (240, 240, 240))
        kept = pt.color_transfer(src, ref, 1.0, keep_brightness=True)
        lum = lambda im: pt.rgb_to_lab(np.asarray(im))[..., 0].mean()
        self.assertAlmostEqual(lum(kept), lum(src), delta=2)

    def test_adjustments(self):
        src = gradient()
        self.assertEqual(pt.adjust(src, pt.Adjustments()).tobytes(), src.tobytes())
        warm = np.asarray(pt.adjust(src, pt.Adjustments(warmth=60)), dtype=float).mean((0, 1))
        base = np.asarray(src, dtype=float).mean((0, 1))
        self.assertGreater(warm[0], base[0])
        self.assertLess(warm[2], base[2])
        brighter = np.asarray(pt.adjust(src, pt.Adjustments(brightness=40)), dtype=float).mean()
        self.assertGreater(brighter, base.mean())
        gray = pt.adjust(src, pt.Adjustments(saturation=-100))
        arr = np.asarray(gray, dtype=int)
        self.assertLessEqual(np.abs(arr[..., 0] - arr[..., 1]).max(), 1)


def identity_cube(n=5, title='Ident'):
    lines = [f'TITLE "{title}"', f'LUT_3D_SIZE {n}']
    for b in range(n):
        for g in range(n):
            for r in range(n):
                lines.append(f'{r / (n - 1):.6f} {g / (n - 1):.6f} {b / (n - 1):.6f}')
    return '\n'.join(lines)


class LutTests(unittest.TestCase):
    def test_identity_lut_keeps_photo(self):
        lut = pt.parse_cube(identity_cube())
        self.assertEqual((lut.size, lut.title), (5, 'Ident'))
        src = gradient()
        out = pt.apply_lut(src, lut)
        self.assertLessEqual(np.abs(np.asarray(out, int) - np.asarray(src, int)).max(), 1)

    def test_swap_channels_lut_and_strength(self):
        n = 2
        rows = [f'{b} {g} {r}' for b in range(n) for g in range(n) for r in range(n)]  # r↔b swap
        lut = pt.parse_cube('LUT_3D_SIZE 2\n' + '\n'.join(rows))
        out = np.asarray(pt.apply_lut(Image.new('RGB', (2, 2), (200, 50, 10)), lut))
        self.assertEqual(tuple(out[0, 0]), (10, 50, 200))
        half = np.asarray(pt.apply_lut(Image.new('RGB', (2, 2), (200, 50, 10)), lut, 0.5))
        self.assertEqual(tuple(half[0, 0]), (105, 50, 105))

    def test_bad_cubes(self):
        for text in ('LUT_1D_SIZE 4\n0 0 0', 'LUT_3D_SIZE 2\n0 0 0', 'no size', 'LUT_3D_SIZE 2\n0 0\n' * 8):
            with self.assertRaises(pt.PhotoToolError):
                pt.parse_cube(text)


class FakeSession:
    """Stands in for LaMa: paints the hole a solid colour, records the input."""
    def __init__(self):
        self.calls = []

    def run(self, _outputs, feeds):
        self.calls.append({k: v.shape for k, v in feeds.items()})
        image = feeds['image'][0].transpose(1, 2, 0) * 255
        mask = feeds['mask'][0, 0][..., None]
        filled = image * (1 - mask) + np.array([10, 200, 30]) * mask
        return [filled.transpose(2, 0, 1)[None].astype(np.float32)]


class RemovalTests(unittest.TestCase):
    def setUp(self):
        self.photo = gradient(400, 300)
        self.mask = Image.new('L', self.photo.size)
        ImageDraw.Draw(self.mask).ellipse((180, 120, 230, 170), fill=255)

    def test_mask_grows_over_soft_edges(self):
        soft = Image.new('L', (40, 40))
        ImageDraw.Draw(soft).rectangle((15, 15, 25, 25), fill=3)  # faint edge pixels count
        grown = pt.prepare_mask(soft, (40, 40), grow=5)
        box = grown.getbbox()
        self.assertLess(box[0], 15)
        self.assertGreater(box[2], 26)

    def test_lama_fills_only_the_mask(self):
        session = FakeSession()
        inp = pt.Inpainter(tempfile.mkdtemp(), session_factory=lambda: session)
        self.assertEqual(inp.engine(), 'lama')
        out, engine = inp.remove(self.photo, self.mask)
        self.assertEqual(engine, 'lama')
        self.assertEqual(session.calls[0], {'image': (1, 3, 512, 512), 'mask': (1, 1, 512, 512)})
        arr, src = np.asarray(out, int), np.asarray(self.photo, int)
        self.assertEqual(tuple(arr[145, 205]), (10, 200, 30))
        self.assertTrue((arr[:60] == src[:60]).all())       # far from the mask: untouched
        self.assertEqual(out.size, self.photo.size)

    def test_empty_mask_and_missing_engine(self):
        inp = pt.Inpainter(tempfile.mkdtemp(), session_factory=FakeSession)
        with self.assertRaises(pt.PhotoToolError):
            inp.remove(self.photo, Image.new('L', self.photo.size))
        bare = pt.Inpainter(tempfile.mkdtemp())
        bare.engine = lambda: 'none'
        with self.assertRaises(pt.PhotoToolError):
            bare.remove(self.photo, self.mask)


class _Response(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class DownloadTests(unittest.TestCase):
    def test_bad_checksum_leaves_nothing(self):
        folder = Path(tempfile.mkdtemp())
        with self.assertRaises(pt.PhotoToolError):
            pt.download_lama(folder, urlopen=lambda *a, **k: _Response(b'x' * 1000))
        self.assertEqual(list(folder.iterdir()), [])

    def test_good_download_is_kept(self):
        folder = Path(tempfile.mkdtemp())
        payload = b'model' * 100
        original = pt.LAMA_SHA256
        pt.LAMA_SHA256 = hashlib.sha256(payload).hexdigest()
        try:
            seen = []
            path = pt.download_lama(folder, urlopen=lambda url, **k: (seen.append(url), _Response(payload))[1])
        finally:
            pt.LAMA_SHA256 = original
        self.assertEqual(path.read_bytes(), payload)
        self.assertIn('huggingface.co/Carve/LaMa-ONNX', seen[0])


class FakeKie:
    def __init__(self, folder):
        self.folder, self.log = Path(folder), []

    def upload(self, path):
        self.log.append(('upload', Path(path).name))
        return 'https://files.example/' + Path(path).name

    def create_task(self, model, task_input, *, approved_usd):
        self.log.append(('create', model, task_input, approved_usd))
        return 't1'

    def wait(self, task_id, on_state=None):
        return {'state': 'success', 'result_urls': ['https://r.example/out.png'], 'credits': 4}

    def download(self, url, destination):
        Image.new('RGB', (64, 48), (1, 2, 3)).save(destination, 'PNG')
        return Path(destination)


class KieTests(unittest.TestCase):
    def setUp(self):
        import usage_ledger
        usage_ledger.reset_memory_for_tests()
        self.folder = Path(tempfile.mkdtemp())
        self.source = self.folder / 'src.jpg'
        gradient().save(self.source)

    def test_needs_prompt_and_price(self):
        with self.assertRaises(pt.PhotoToolError):
            pt.kie_edit(self.source, ' ', self.folder / 'o.png', approved_usd=0.02, client=FakeKie(self.folder))
        with self.assertRaises(pt.PhotoToolError):
            pt.kie_edit(self.source, 'чашка', self.folder / 'o.png', approved_usd=None, client=FakeKie(self.folder))

    def test_edit_flow_with_reference(self):
        ref = self.folder / 'ref.jpg'
        gradient(tint=(40, 0, 0)).save(ref)
        client = FakeKie(self.folder)
        out = pt.kie_edit(self.source, 'добавь чашку', self.folder / 'o.png', approved_usd=0.02,
                          reference=ref, client=client)
        create = [e for e in client.log if e[0] == 'create'][0]
        self.assertEqual(create[1], pt.KIE_EDIT_MODEL)
        self.assertEqual(create[2]['image_urls'], ['https://files.example/src.jpg', 'https://files.example/ref.jpg'])
        self.assertIn('эталон', create[2]['prompt'])
        with Image.open(out) as im:
            self.assertEqual((im.format, im.size), ('PNG', (64, 48)))
        self.assertFalse((self.folder / 'o_kie.bin').exists())
        import usage_ledger
        entry = usage_ledger.entries()[-1]
        self.assertEqual((entry['provider'], entry['model']), ('kie', pt.KIE_EDIT_MODEL))
        self.assertAlmostEqual(entry['cost_usd'], 0.02)

    def test_result_never_overwrites(self):
        target = self.folder / 'exists.jpg'
        target.write_bytes(b'old')
        with self.assertRaises(FileExistsError):
            pt.save_result(gradient(), target)
        self.assertEqual(target.read_bytes(), b'old')


class RoutingTests(unittest.TestCase):
    def test_classify(self):
        import photo_panel as pp
        self.assertEqual(pp.classify('сделай теплее, как на эталоне'), 'color')
        self.assertEqual(pp.classify('убери провод слева'), 'remove')
        self.assertEqual(pp.classify('убери фон'), 'generative')
        self.assertEqual(pp.classify('добавь на стол чашку'), 'generative')
        self.assertEqual(pp.classify('замени цвет вывески'), 'generative')

    def test_adjustments_from_text(self):
        import photo_panel as pp
        a = pp.adjustments_from_text('сделай ярче и теплее, сочнее')
        self.assertEqual((a.brightness, a.warmth, a.saturation), (15, 25, 20))
        self.assertTrue(pp.adjustments_from_text('просто так').is_neutral())


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, hashlib, json, sys, time
faulthandler.dump_traceback_later(150, exit=True)
from pathlib import Path
from PIL import Image, ImageDraw
from PySide6.QtWidgets import QApplication, QMessageBox
messages = []
QMessageBox.warning = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[1:]))
import app as appmod
import photo_tools as pt
from test_stage7_photo_tools import FakeSession, gradient
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid)
photo = Path(sys.argv[1]); gradient(400, 300).save(photo)
digest = hashlib.sha256(photo.read_bytes()).hexdigest()
def pump(n=6):
    for _ in range(n):
        qapp.processEvents()
out = {}
studio.show_section('content'); pump()
out['button'] = studio.photo_tools_button.isVisible()
studio.source.show_file(str(photo))
out['generative_without_key'] = studio.route_photo_tools('добавь на стол чашку')
out['routed'] = studio.route_photo_tools('убери провод')
d = studio.photo_tools_dialog; pump()
out['tab'] = d.tabs.tabText(d.tabs.currentIndex())
d.inpainter = pt.Inpainter(Path(sys.argv[1]).parent, session_factory=FakeSession)
mask = Image.new('L', (d.canvas.photo.width(), d.canvas.photo.height()))
ImageDraw.Draw(mask).rectangle((150, 100, 220, 160), fill=255)
from PySide6.QtGui import QImage
import io
rgba = Image.new('RGBA', mask.size, (235, 40, 40, 0)); rgba.putalpha(mask)
b = io.BytesIO(); rgba.save(b, 'PNG')
d.canvas.mask = QImage.fromData(b.getvalue(), 'PNG').convertToFormat(QImage.Format.Format_ARGB32)
d.warmth.setValue(40)
d.remove_object()
t = time.time()
while d.job is not None and time.time() - t < 60:
    pump(2); time.sleep(0.02)
pump()
out['undo'] = len(d.undo)
d.save_version(); pump()
saved = Path(studio.result_versions[0])
out['saved_dir'] = saved.parent.name
with Image.open(saved) as im:
    px = im.convert('RGB').getpixel((int(185 * im.width / 400), int(130 * im.height / 300)))
out['filled'] = list(px)
out['source_unchanged'] = hashlib.sha256(photo.read_bytes()).hexdigest() == digest
out['db'] = studio.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='result'", (pid,)).fetchone()[0]
out['messages'] = [list(m) for m in messages]
d.reject(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False))
''')


class StudioPhotoTests(unittest.TestCase):
    def test_real_window_removes_object_and_saves_version(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT, str(Path(media) / 'photo.jpg')],
                                  cwd=str(HERE), env=env, capture_output=True, text=True, timeout=240)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertTrue(out['button'])
        self.assertFalse(out['generative_without_key'])
        self.assertTrue(out['routed'])
        self.assertEqual(out['tab'], 'Удалить объект')
        self.assertEqual(out['undo'], 2)            # colour baked first, then the removal
        self.assertEqual(out['saved_dir'], 'processed')
        r, g, b = out['filled']
        self.assertTrue(g > 150 and r < 120, out['filled'])
        self.assertTrue(out['source_unchanged'])
        self.assertEqual(out['db'], 1)
        self.assertEqual(out['messages'], [])


if __name__ == '__main__':
    unittest.main()
