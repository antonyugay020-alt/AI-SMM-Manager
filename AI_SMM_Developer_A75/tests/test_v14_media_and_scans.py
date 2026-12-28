"""1.4: the chain picks the file of a media task; scans keep their tables; pages are found by look."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import media_pick as mp  # noqa: E402
import ocr_reader as ocr  # noqa: E402
import project_intake as intake  # noqa: E402
import task_chain as tc  # noqa: E402
from assistant_tasks import add_tasks  # noqa: E402
from test_v13_task_chain import ChainStudio  # noqa: E402


def post(key, topic, day=None, fmt='Reels'):
    return SimpleNamespace(key=key, topic=topic, day=day, format=fmt, media_kind='video' if fmt == 'Reels' else 'image')


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, *names):
        out = []
        for n in names:
            p = self.dir / n
            p.write_bytes(b'x')
            out.append(str(p))
        return out


class Pick(Files):
    def test_the_file_linked_to_the_named_post(self):
        a, b = self.make('IMG_001.mp4', 'IMG_002.mp4')
        posts = [post('k1', 'Витамины зимой'), post('k2', 'Доставка за 2 часа')]
        got = mp.pick('Обработай видео для поста про доставку в стиле акварели', 'video', [a, b],
                      posts=posts, links={'k2': [b]})
        self.assertEqual(got.path, b)
        self.assertIn('привязан к посту «Доставка за 2 часа»', got.why())

    def test_words_in_the_file_name(self):
        files = self.make('vitrina.jpg', 'аптека_витрина_зима.jpg', 'фармацевт.jpg')
        got = mp.pick('Сделай фото витрины теплее', 'photo', files)
        self.assertEqual(Path(got.path).name, 'аптека_витрина_зима.jpg')

    def test_the_only_file_of_the_kind(self):
        files = self.make('a.jpg', 'b.jpg', 'clip.mov')
        got = mp.pick('Обрежь видео до 15 секунд', 'video', files)
        self.assertEqual(Path(got.path).name, 'clip.mov')
        self.assertIn('единственное видео', got.why())

    def test_unclear_means_no_pick_but_choices(self):
        files = self.make('1.jpg', '2.jpg', '3.jpg')
        got = mp.pick('Сделай фото ярче', 'photo', files)
        self.assertFalse(got.found)
        self.assertEqual(len(got.choices), 3)

    def test_post_date_helps(self):
        a, b = self.make('2027-01-05_shop.jpg', '2026-11-01_shop.jpg')
        posts = [post('k1', 'Знакомство с командой', day=date(2027, 1, 5), fmt='Пост')]
        got = mp.pick('Обработай фото к посту знакомство с командой', 'photo', [a, b], posts=posts)
        self.assertEqual(got.path, a)


class Chain(Files):
    def setUp(self):
        super().setUp()
        self.studio = ChainStudio(self.dir)
        self.chain = tc.TaskChain(self.studio)

    def test_card_shows_the_file_and_the_run_selects_it(self):
        files = self.make('витрина.jpg', 'команда.jpg')
        self.studio.asset_paths = files
        add_tasks(self.studio.db, 'p1', [{'title': 'Сделай фото витрины теплее', 'section': 'media'}])
        mine, _ = self.chain.plan('p1')
        self.assertEqual(Path(mine[0].media).name, 'витрина.jpg')
        text = tc.card_text(mine, [])
        self.assertIn('файл: витрина.jpg', text)
        self.chain.start('p1', mine)
        self.assertEqual(self.studio.source.path, files[0])
        self.assertEqual(self.studio.sent, ['Сделай фото витрины теплее'])

    def test_a_missing_file_stops_the_task_with_a_reason(self):
        add_tasks(self.studio.db, 'p1', [{'title': 'Сделай фото витрины теплее', 'section': 'media'}])
        mine, _ = self.chain.plan('p1')
        from dataclasses import replace
        self.chain.start('p1', [replace(mine[0], media=str(self.dir / 'нет.jpg'))])
        self.assertFalse(self.chain.active)
        self.assertEqual(self.studio.sent, [])
        self.assertIn('не удалось открыть файл «нет.jpg»', self.studio.chat[-1][1])

    def test_dialog_choice_and_unpicked_task(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        files = self.make('1.jpg', '2.jpg')
        self.studio.asset_paths = files
        add_tasks(self.studio.db, 'p1', [{'title': 'Сделай фото ярче', 'section': 'media'},
                                          {'title': 'Подбери хэштеги для поста', 'section': 'other'}])
        mine, _ = self.chain.plan('p1')
        dialog = tc.make_dialog(tc.card_text(mine, []), mine, choices=self.chain.choices)
        media_box = dialog.boxes[0][0]
        self.assertFalse(media_box.isChecked())                      # no clear file: not run by default
        self.assertEqual([t.title for t in dialog.selected()], ['Подбери хэштеги для поста'])
        combo = dialog.files[mine[0].id]
        combo.setCurrentIndex(2)                                     # the owner picks 2.jpg
        self.assertTrue(media_box.isChecked())
        chosen = dialog.selected()[0]
        self.assertEqual((Path(chosen.media).name, chosen.media_why), ('2.jpg', 'выбран вами'))


class ScanLayout(unittest.TestCase):
    def box(self, x, y, w, h=40):
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]

    def test_rows_and_columns_become_a_table(self):
        texts = ['ПРАЙС-ЛИСТ', 'Товар', 'Цена', 'Витамин С', '320', 'Термометр', '450']
        boxes = [self.box(60, 40, 300), self.box(60, 160, 120), self.box(600, 160, 90),
                 self.box(60, 270, 200), self.box(600, 270, 60), self.box(60, 380, 220), self.box(600, 380, 60)]
        self.assertEqual(ocr.layout(texts, boxes),
                         'ПРАЙС-ЛИСТ\n| Товар | Цена |\n|---|---|\n| Витамин С | 320 |\n| Термометр | 450 |')

    def test_words_of_one_line_are_joined_and_paragraphs_kept(self):
        texts = ['Доставка', 'по району', 'за 2 часа', 'Звоните']
        boxes = [self.box(60, 40, 160), self.box(240, 42, 160), self.box(420, 41, 150), self.box(60, 140, 140)]
        self.assertEqual(ocr.layout(texts, boxes), 'Доставка по району за 2 часа\nЗвоните')

    def test_without_boxes(self):
        self.assertEqual(ocr.layout(['а', 'б'], None), 'а\nб')


def page(path, *, ink=True, color=(236, 233, 226), size=(1200, 1600)):
    from PIL import Image, ImageDraw
    im = Image.new('RGB', size, color)
    draw = ImageDraw.Draw(im)
    if ink:
        for i in range(28):
            draw.rectangle((80, 80 + i * 50, 80 + 900 - (i % 4) * 120, 96 + i * 50), fill=(30, 30, 30))
    im.save(path)
    return path


class PageLook(Files):
    def test_a_page_and_not_a_product(self):
        from PIL import Image, ImageDraw
        self.assertTrue(ocr.looks_like_document(page(self.dir / 'IMG_4512.jpg')))
        product = Image.new('RGB', (800, 600), 'white')
        ImageDraw.Draw(product).rectangle((250, 150, 550, 450), fill=(200, 30, 60))
        product.save(self.dir / 'IMG_4513.jpg')
        self.assertFalse(ocr.looks_like_document(self.dir / 'IMG_4513.jpg'))
        self.assertFalse(ocr.looks_like_document(page(self.dir / 'blank.jpg', ink=False)))
        self.assertFalse(ocr.looks_like_document(page(self.dir / 'blue.jpg', color=(40, 120, 200))))

    def test_intake_reads_a_page_photo_without_a_telling_name(self):
        page(self.dir / 'IMG_4512.jpg')
        items = intake.scan([self.dir])
        self.assertTrue(items[0].needs_ocr)
        lines = ['Договор поставки витаминов для сети аптек «Здоровье рядом»', 'Срок действия 12 месяцев']
        engine = lambda image: SimpleNamespace(txts=tuple(lines), scores=(0.95, 0.93), boxes=None)
        intake.ocr_items(items, lambda p: ocr.read_local(p, engine))
        self.assertEqual(items[0].kind, 'document')

    def test_a_photo_with_a_short_sign_stays_a_photo(self):
        page(self.dir / 'IMG_4512.jpg')
        items = intake.scan([self.dir])
        engine = lambda image: SimpleNamespace(txts=('СКИДКИ', '-50%'), scores=(0.99, 0.98), boxes=None)
        intake.ocr_items(items, lambda p: ocr.read_local(p, engine))
        self.assertEqual((items[0].kind, items[0].include), ('media', True))


if __name__ == '__main__':
    unittest.main()


UNATTENDED_SCRIPT = r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(150, exit=True)
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMessageBox
asked = []
QMessageBox.warning = staticmethod(lambda *a, **k: asked.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: asked.append(a[1:]))
QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a[1:]) or QMessageBox.StandardButton.No)
import app as appmod
from test_stage7_photo_tools import gradient
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
studio.refresh_projects(pid)
photo = Path(sys.argv[1]); gradient(400, 300).save(photo)
def pump(n=6):
    for _ in range(n):
        qapp.processEvents()
studio.source.show_file(str(photo)); pump()
chain = studio.task_chain
outcomes = {}
for label, text in (('color', 'сделай фото теплее и ярче'), ('remove', 'убери провод с фото')):
    chain.project_id, chain.turn_id = pid, 'turn-' + label     # the chain owns this turn
    studio.task_dialogue_turn_id = chain.turn_id
    chain.media = None
    routed = studio.route_photo_tools(text)
    t = time.time()
    while chain.media == 'running' and time.time() - t < 30:
        pump(2); time.sleep(0.02)
    pump()
    outcomes[label] = {'routed': routed, 'media': chain.media,
                       'window_left': bool(getattr(studio, 'photo_tools_dialog', None))}
chain.project_id = chain.turn_id = None
db = studio.db.execute("SELECT COUNT(*) FROM project_files WHERE project_id=? AND kind='result'", (pid,)).fetchone()[0]
print('RESULT' + json.dumps({'outcomes': outcomes, 'results': db, 'asked': [list(map(str, a)) for a in asked]},
                            ensure_ascii=False))
'''


class Unattended(unittest.TestCase):
    """A photo task of the chain is applied and saved without a click; removal is left to the owner."""

    def test_colour_saved_and_removal_reported(self):
        import json
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', UNATTENDED_SCRIPT, str(Path(media) / 'photo.jpg')],
                                  cwd=str(HERE), env=env, capture_output=True, text=True, timeout=240)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertEqual(out['outcomes']['color'], {'routed': True, 'media': 'ok', 'window_left': False})
        removal = out['outcomes']['remove']
        self.assertTrue(removal['routed'])
        self.assertIn('кистью', removal['media'])
        self.assertFalse(removal['window_left'])
        self.assertEqual(out['results'], 1)
        self.assertEqual(out['asked'], [])          # no window asked the owner anything


class ChainWaitsForThePhoto(Files):
    def test_resolved_turn_waits_then_finishes_or_fails(self):
        studio = ChainStudio(self.dir)
        chain = tc.TaskChain(studio)
        add_tasks(studio.db, 'p1', [{'title': 'Сделай фото витрины теплее', 'section': 'media'}])
        files = self.make('витрина.jpg')
        studio.asset_paths = files
        mine, _ = chain.plan('p1')
        chain.start('p1', mine)
        finish = chain.media_started()
        studio.photo_tools_dialog = object()         # the tools window is working on it
        studio.finish()                              # the dialogue turn resolves at once
        studio.operation('media_edit')
        chain.poll()
        self.assertTrue(chain.active)                # still waiting for the photo tools
        finish(False, 'убрать объект можно только выделив его кистью')
        chain.poll()
        self.assertFalse(chain.active)
        self.assertIn('кистью', studio.chat[-1][1])


class ToolsClosedByHand(Files):
    def test_a_closed_window_ends_the_wait(self):
        studio = ChainStudio(self.dir)
        chain = tc.TaskChain(studio)
        add_tasks(studio.db, 'p1', [{'title': 'Сделай фото витрины теплее', 'section': 'media'}])
        studio.asset_paths = self.make('витрина.jpg')
        mine, _ = chain.plan('p1')
        chain.start('p1', mine)
        chain.media_started()
        studio.photo_tools_dialog = None             # the owner closed it without saving
        studio.finish()
        studio.operation('media_edit')
        chain.poll()
        self.assertFalse(chain.active)
        self.assertIn('закрыто до сохранения', studio.chat[-1][1])


class StoredUnderServiceNames(Files):
    """Imported files lie on disk as originals/<id>.jpg; the owner's names are in the database
    (the 1.4-rc1 owner run: nothing was picked because only the service names were compared)."""

    def stored(self, db, project, *names):
        db.execute('CREATE TABLE IF NOT EXISTS assets(id TEXT, project_id TEXT, original_name TEXT, '
                   'stored_path TEXT, sha256 TEXT, imported_at TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS project_files(id TEXT, project_id TEXT, kind TEXT, '
                   'display_name TEXT, path TEXT, created_at TEXT)')
        paths = []
        for i, name in enumerate(names):
            path = self.make(f'9db1aed7b6a47e098ab7b333736{i:04d}.jpg')[0]
            db.execute('INSERT INTO assets VALUES(?,?,?,?,?,?)', (str(i), project, name, path, '', ''))
            db.execute('INSERT INTO project_files VALUES(?,?,?,?,?,?)',
                       (f'f{i}', project, 'source', name, path, ''))
            paths.append(path)
        return paths

    def test_pick_uses_the_owner_names(self):
        import sqlite3
        db = sqlite3.connect(':memory:')
        shop, team = self.stored(db, 'p1', 'витрина_аптеки.jpg', 'команда.jpg')
        names = mp.file_names(db, 'p1')
        self.assertEqual(mp.pick('Сделай фото витрины теплее', 'photo', [shop, team]).path, '')
        found = mp.pick('Сделай фото витрины теплее', 'photo', [shop, team], names=names)
        self.assertEqual(found.path, shop)
        self.assertEqual(mp.name_of(found.path, names), 'витрина_аптеки.jpg')
        self.assertEqual(mp.file_names(db, 'другой'), {})

    def test_chain_card_shows_the_owner_name(self):
        studio = ChainStudio(self.dir)
        shop, team = self.stored(studio.db, 'p1', 'витрина_аптеки.jpg', 'команда.jpg')
        studio.asset_paths = [shop, team]
        add_tasks(studio.db, 'p1', [{'title': 'Сделай фото витрины теплее', 'section': 'media'}])
        chain = tc.TaskChain(studio)
        mine, _ = chain.plan('p1')
        self.assertEqual(mine[0].media, shop)
        self.assertEqual(mine[0].media_name, 'витрина_аптеки.jpg')
        card = tc.card_text(mine, [])
        self.assertIn('файл: витрина_аптеки.jpg', card)
        self.assertNotIn('9db1aed7', card)

    def test_post_suggestions_read_names_and_dates(self):
        import post_media as pm
        import sqlite3
        db = sqlite3.connect(':memory:')
        (stored,) = self.stored(db, 'p1', 'советы фармацевта 2026-12-20.jpg')
        names = pm.file_names(db, 'p1')
        post = SimpleNamespace(media_kind='image', topic='Советы фармацевта', day=date(2026, 12, 20), format='пост')
        s = pm.suggest(post, [stored], names=names)[0]
        self.assertIn('та же дата', s.reasons)
        self.assertIn('слова темы в имени файла', s.reasons)
