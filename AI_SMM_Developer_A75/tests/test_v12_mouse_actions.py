"""1.2-rc1: copy, duplicate, several documents at once, the trash, board cards, chat → task."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import assistant_tasks as at
import document_model as dm
import object_actions as oa


class FakeCore:
    """The document calls object_actions makes, on a plain SQLite database."""
    def __init__(self, db):
        self.db = db
        self.deleted = []
        self.controls = SimpleNamespace(backup_and_delete=self._delete)

    def create_document(self, exporter, *, project_id, document_id, kind, title, content, created_at):
        with self.db:
            self.db.execute('INSERT INTO manager_documents VALUES(?,?,?,?,?,?,?)',
                            (document_id, project_id, kind, title, content, created_at, created_at))

    def _delete(self, project_id, scope, *, selected_ids=()):
        assert scope == 'documents'
        with self.db:
            for ident in selected_ids:
                self.db.execute('DELETE FROM manager_documents WHERE id=? AND project_id=?', (ident, project_id))
        self.deleted.append(selected_ids)
        return SimpleNamespace(backup=Path('backup.zip'))


def database():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE manager_documents(id TEXT PRIMARY KEY, project_id TEXT, kind TEXT, title TEXT,'
               ' content TEXT, created_at TEXT, updated_at TEXT)')
    db.execute('CREATE TABLE document_versions(id INTEGER PRIMARY KEY, project_id TEXT, document_id TEXT,'
               ' kind TEXT, title TEXT, content TEXT, saved_at TEXT, replaced_at TEXT)')
    return db


class ObjectActions(unittest.TestCase):
    def setUp(self):
        self.db = database()
        self.core = FakeCore(self.db)
        self.core.create_document(None, project_id='p1', document_id='d1', kind='strategy', title='Стратегия',
                                  content='текст', created_at='2026-12-01T10:00:00')

    def titles(self, project='p1'):
        return sorted(t for (t,) in self.db.execute('SELECT title FROM manager_documents WHERE project_id=?',
                                                    (project,)))

    def test_duplicate_names_copies_in_turn(self):
        oa.copy_documents(self.core, None, 'p1', ['d1'])
        copy = oa.copy_documents(self.core, None, 'p1', ['d1'])
        oa.copy_documents(self.core, None, 'p1', copy)       # a copy of a copy: no «(копия) (копия)»
        self.assertEqual(self.titles(), ['Стратегия', 'Стратегия (копия 2)', 'Стратегия (копия 3)',
                                         'Стратегия (копия)'])

    def test_copy_to_another_project_keeps_title_and_text(self):
        new = oa.copy_documents(self.core, None, 'p1', ['d1'], target_project='p2', kind='plans')
        row = self.db.execute('SELECT project_id,kind,title,content FROM manager_documents WHERE id=?',
                              (new[0],)).fetchone()
        self.assertEqual(row, ('p2', 'plans', 'Стратегия', 'текст'))

    def test_trash_and_restore_under_the_same_identity(self):
        oa.trash_documents(self.core, 'p1', ['d1'])
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.core.deleted, [('d1',)])       # the verified-backup deletion ran
        items = oa.list_trash(self.db, 'p1')
        self.assertEqual([(i['title'], i['section']) for i in items], [('Стратегия', 'strategy')])
        ident = oa.restore(self.core, None, 'p1', items[0]['id'])
        self.assertEqual(ident, 'd1')                        # versions find their document again
        self.assertEqual(self.titles(), ['Стратегия'])
        self.assertEqual(oa.list_trash(self.db, 'p1'), [])

    def test_restore_beside_a_document_with_the_same_title(self):
        oa.trash_documents(self.core, 'p1', ['d1'])
        self.core.create_document(None, project_id='p1', document_id='d2', kind='strategy', title='Стратегия',
                                  content='новая', created_at='2026-12-02T10:00:00')
        oa.restore(self.core, None, 'p1', oa.list_trash(self.db, 'p1')[0]['id'])
        self.assertEqual(self.titles(), ['Стратегия', 'Стратегия (восстановлен)'])

    def test_purge_drops_orphan_versions_and_old_items_expire(self):
        with self.db:
            self.db.execute("INSERT INTO document_versions(project_id,document_id,kind,title,content,saved_at,"
                            "replaced_at) VALUES('p1','d1','strategy','С','старый','x','y')")
        oa.trash_documents(self.core, 'p1', ['d1'])
        self.assertEqual(oa.purge(self.db, 'p1'), 1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM document_versions').fetchone()[0], 0)
        self.core.create_document(None, project_id='p1', document_id='d3', kind='plans', title='План',
                                  content='', created_at='2026-12-01T10:00:00')
        oa.trash_documents(self.core, 'p1', ['d3'])
        with self.db:
            self.db.execute("UPDATE trash_items SET deleted_at='2026-10-01T10:00:00'")
        from datetime import datetime
        self.assertEqual(oa.purge_expired(self.db, now=datetime(2026, 12, 26)), 1)
        self.assertEqual(oa.list_trash(self.db, 'p1'), [])

    def test_trash_table_belongs_to_the_project(self):
        oa.install(self.db)
        cols = [r[1] for r in self.db.execute('PRAGMA table_info(trash_items)')]
        self.assertIn('project_id', cols)    # backed up and removed with its project


class BoardCards(unittest.TestCase):
    TEXT = '# Задачи\n\n- [ ] **Снять рилс** — Стратегия\n  детали к рилсу\n- [x] Пост\n'

    def test_remove_checklist_card_with_its_details(self):
        item = dm.tasks(self.TEXT)[0]
        self.assertEqual(dm.remove_task(self.TEXT, item), '# Задачи\n\n- [x] Пост\n')

    def test_remove_table_row(self):
        text = '| Задача | Статус |\n|---|---|\n| a | todo |\n| b | done |\n'
        self.assertEqual([t.title for t in dm.tasks(dm.remove_task(text, dm.tasks(text)[0]))], ['b'])

    def test_remove_rejects_a_changed_text(self):
        item = dm.tasks(self.TEXT)[0]
        with self.assertRaises(ValueError):
            dm.remove_task('другой текст', item)

    def test_conversation_tasks_keep_their_column(self):
        db = sqlite3.connect(':memory:')
        saved = at.add_tasks(db, 'p1', [{'title': 'Снять рилс', 'section': 'strategy'},
                                        {'title': 'Пост про доставку', 'section': 'calendar'}])
        card = dm.tasks(at.render_document(at.list_tasks(db, 'p1')))[0]
        self.assertEqual(at.apply_board_change(db, 'p1', card.title, 'В работе'), saved[0]['id'])
        second = dm.tasks(at.render_document(at.list_tasks(db, 'p1', status=None)))[1]
        at.apply_board_change(db, 'p1', second.title, None)          # deleted on the board
        rendered = at.render_document([t for t in at.list_tasks(db, 'p1', status=None) if t['status'] != 'dropped'])
        cards = dm.tasks(rendered)
        self.assertEqual([(c.title, c.status) for c in cards], [('Снять рилс — Стратегия', 'В работе')])
        self.assertIn("status=None", Path(HERE / 'assistant_tasks.py').read_text(encoding='utf-8'))


GUI_SCRIPT = textwrap.dedent(r'''
import faulthandler, json, sys, time
faulthandler.dump_traceback_later(200, exit=True)
from PySide6.QtCore import Qt, QMimeData, QPoint
from PySide6.QtWidgets import QApplication, QMessageBox, QInputDialog, QMenu
messages = []
QMessageBox.warning = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QInputDialog.getText = staticmethod(lambda *a, **k: ('Из чата', True))
import app as appmod
import object_actions as oa
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
p1 = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', '', appmod.now())
p2 = studio.core.projects.create(appmod.storage_base(), 'Кофейня', 'Кофейня', '', appmod.now())
def pump(n=8):
    for _ in range(n):
        qapp.processEvents(); time.sleep(0.02)
studio.refresh_projects(p1); pump()
studio.show_section('strategy'); pump()
for title in ('Стратегия А', 'Стратегия Б'):
    QInputDialog.getText = staticmethod(lambda *a, t=title, **k: (t, True))
    studio.create_manager_document(); pump()
def docs(pid, kind=None):
    return sorted((t, k) for _, t, k, _ in studio.core.data.documents(pid, kind=kind))
m = studio.mouse
out = {'selection_mode': str(studio.document_list.selectionMode())}
studio.document_list.selectAll(); pump()
out['selected'] = len(m.selected_ids())
m.duplicate(); pump()
out['after_duplicate'] = docs(p1)
studio.document_list.clearSelection()
ids = [i for i in studio.document_ids][:2]
for row in range(2): studio.document_list.item(row).setSelected(True)
m.copy(); studio.refresh_projects(p2); pump(); studio.show_section('plans'); pump(); m.paste(); pump()
out['pasted_in_p2'] = docs(p2)
studio.refresh_projects(p1); pump(); studio.show_section('strategy'); pump()
studio.document_list.clearSelection()
for row in range(2): studio.document_list.item(row).setSelected(True)
moving = m.selected_ids()
out['moved'] = m.drop_on_section(moving, 'plans', False); pump()
out['after_move'] = docs(p1)
out['section_after_move'] = studio.active_section
out['copied'] = m.drop_on_section(moving[:1], 'analytics', True); pump()
out['analytics'] = docs(p1, 'analytics')
studio.show_section('plans'); pump()
studio.document_list.selectAll(); pump()
m.delete_selected(); pump()
out['plans_left'] = docs(p1, 'plans')
out['trash'] = sorted(i['title'] for i in oa.list_trash(studio.db, p1))
dialog = oa and __import__('mouse_actions_ui').TrashDialog(m, studio)
dialog.listing.selectAll(); dialog.restore(); pump()
out['restored'] = docs(p1, 'plans')
out['trash_after_restore'] = len(oa.list_trash(studio.db, p1))
studio.document_list.setCurrentRow(0); pump()
studio.delete_manager_document(); pump()
out['button_delete_in_trash'] = len(oa.list_trash(studio.db, p1))
studio.chat.setPlainText('Снять сторис про доставку в субботу')
m.chat_to_task('Снять сторис про доставку в субботу'); pump()
m.chat_to_rule('Не писать слово «дёшево»'); pump()
from assistant_tasks import list_tasks
from project_rules import list_rules
out['task'] = [t['title'] for t in list_tasks(studio.db, p1)]
out['rule'] = [r['text'] for r in list_rules(studio.db, p1)]
out['tasks_doc'] = docs(p1, 'tasks')
QInputDialog.getText = staticmethod(lambda *a, **k: ('Из чата', True))
m.chat_to_document('Текст из разговора', 'analytics'); pump()
out['chat_doc'] = docs(p1, 'analytics')
menus = []
def record(menu, *a, **k):
    def walk(m, prefix=''):
        for act in m.actions():
            if act.menu(): walk(act.menu(), prefix + act.text() + ' > ')
            elif act.text(): menus.append(prefix + act.text().split('\t')[0])
    walk(menu); return None
import mouse_actions_ui, document_views
mouse_actions_ui.popup = record
document_views.popup = record
studio.show_section('plans'); pump()
rect = studio.document_list.visualItemRect(studio.document_list.item(0))
m.document_menu(rect.center()); pump()
out['doc_menu'] = list(menus); menus.clear()
m.chat_menu(QPoint(5, 5)); pump()
out['chat_menu'] = list(menus); menus.clear()
m.project_menu(QPoint(5, 5)); pump()
out['project_menu'] = list(menus); menus.clear()
from document_views import TaskBoard
import document_model as dm
board = TaskBoard(dm.tasks('- [ ] Снять рилс\n- [x] Пост\n'))
col = board.columns['К работе']; board.resize(600, 300); board.show(); pump()
board.card_menu(col, col.visualItemRect(col.item(0)).center()); pump()
out['board_menu'] = list(menus)
out['messages'] = [list(map(str, x)) for x in messages]
studio.close(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False), flush=True)
''')


class StudioMouseActions(unittest.TestCase):
    def test_real_window_copy_move_trash_restore_and_chat(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=400)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertEqual(out['messages'], [])
        self.assertIn('ExtendedSelection', out['selection_mode'])
        self.assertEqual(out['selected'], 2)
        self.assertEqual([t for t, _ in out['after_duplicate']],
                         ['Стратегия А', 'Стратегия А (копия)', 'Стратегия Б', 'Стратегия Б (копия)'])
        self.assertEqual(len(out['pasted_in_p2']), 2)
        self.assertTrue(all(k == 'plans' for _, k in out['pasted_in_p2']))
        self.assertTrue(out['moved'])
        self.assertEqual(out['section_after_move'], 'plans')
        self.assertEqual(sum(1 for _, k in out['after_move'] if k == 'plans'), 2)
        self.assertTrue(out['copied'])
        self.assertEqual(len(out['analytics']), 1)
        self.assertEqual(out['plans_left'], [])
        self.assertEqual(len(out['trash']), 2)
        self.assertEqual(len(out['restored']), 2)
        self.assertEqual(out['trash_after_restore'], 0)
        self.assertEqual(out['button_delete_in_trash'], 1)    # the «Удалить» button uses the trash too
        self.assertEqual(out['task'], ['Снять сторис про доставку в субботу'])
        self.assertEqual(out['rule'], ['Не писать слово «дёшево»'])
        self.assertEqual(len(out['tasks_doc']), 1)
        self.assertIn(['Из чата', 'analytics'], out['chat_doc'])
        for label in ('Переименовать', 'Дублировать', 'Копировать', 'Вставить', 'Переместить в раздел > Аналитика',
                      'Копировать в проект > Кофейня', 'Удалить в корзину', 'Корзина…'):
            self.assertIn(label, out['doc_menu'])
        self.assertTrue(any(x.startswith('Сделать задачей') for x in out['chat_menu']), out['chat_menu'])
        self.assertIn('Сделать правилом проекта', out['chat_menu'])
        self.assertIn('Создать документ из текста > Стратегии', out['chat_menu'])
        self.assertIn('Корзина проекта…', out['project_menu'])
        self.assertEqual(out['board_menu'], ['Перенести в > К работе', 'Перенести в > В работе',
                                             'Перенести в > Готово', 'Скопировать текст', 'Удалить задачу'])


MONTAGE_SCRIPT = textwrap.dedent(r"""
import faulthandler, json, subprocess, sys, time
faulthandler.dump_traceback_later(200, exit=True)
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QListWidgetItem
messages = []
QMessageBox.warning = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.information = staticmethod(lambda *a, **k: messages.append(a[1:]))
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
import app as appmod
qapp = QApplication.instance() or QApplication([])
studio = appmod.Studio(); studio.resize(1400, 900); studio.show()
pid = studio.core.projects.create(appmod.storage_base(), 'Видео', 'Видео', '', appmod.now())
studio.refresh_projects(pid)
def pump(n=8):
    for _ in range(n):
        qapp.processEvents(); time.sleep(0.02)
media = Path(sys.argv[1]); clips = []
for i, colour in enumerate(('red', 'blue')):
    clip = media / f'клип {i}.mp4'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    f'color=c={colour}:s=320x240:d=1', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono',
                    '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(clip)], check=True)
    clips.append(str(clip))
studio.show_section('content'); pump()
out = {'engine_mode': studio.engine_mode}
out['one_clip'] = studio.assemble_video_timeline() is None
for clip in clips:
    entry = QListWidgetItem(Path(clip).name); entry.setData(Qt.UserRole, clip); studio.video_timeline.addItem(entry)
studio.video_assemble_aspect.setCurrentIndex(1)
worker = studio.assemble_video_timeline()
out['started'] = worker is not None
for _ in range(600):
    pump(1)
    if worker is not None and worker.isFinished(): break
pump(20)
done = sorted(p for p in studio.core.workspace(pid).joinpath('processed').glob('*.mp4'))
out['outputs'] = len(done)
if done:
    probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                            'stream=width,height:format=duration', '-of', 'json', str(done[-1])],
                           capture_output=True, text=True, encoding='utf-8')
    info = json.loads(probe.stdout)
    out['size'] = [info['streams'][0]['width'], info['streams'][0]['height']]
    out['duration'] = float(info['format']['duration'])
out['messages'] = [list(map(str, x)) for x in messages]
studio.close(); pump()
print('RESULT' + json.dumps(out, ensure_ascii=False), flush=True)
""")


class MontagePage(unittest.TestCase):
    @unittest.skipUnless(__import__('shutil').which('ffmpeg'), 'FFmpeg is not installed')
    def test_assemble_button_joins_the_timeline(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as media:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='', KIE_AI_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', MONTAGE_SCRIPT, media], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=400)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertTrue(out['one_clip'])                  # fewer than two clips: explained, nothing started
        self.assertEqual(len(out['messages']), 1)
        self.assertTrue(out['started'])
        self.assertEqual(out['outputs'], 1)
        width, height = out['size']
        self.assertAlmostEqual(width / height, 9 / 16, places=1)
        self.assertGreater(out['duration'], 1.5)          # both one-second clips are in the result
        self.assertEqual(out['engine_mode'], 1)           # no local image editor on this machine: Kie


if __name__ == '__main__':
    unittest.main()
