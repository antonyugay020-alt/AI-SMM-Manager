"""Stage 5: linked documents, version history, «было → стало» proposals (Q21)."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import document_links as dl
import document_sync as ds

HERE = Path(__file__).resolve().parent


def make_db():
    db = sqlite3.connect(':memory:', isolation_level=None)
    db.execute('''CREATE TABLE manager_documents (id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
        kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
    dl.install(db)
    dl.install(db)  # idempotent
    return db


def add(db, ident, kind, content, project='p', when='2026-12-01'):
    db.execute('INSERT INTO manager_documents VALUES (?,?,?,?,?,?,?)',
               (ident, project, kind, ident.title(), content, when, when))
    return dl.auto_link_new_document(db, project, ident, kind)


def edit(db, ident, content, when='2026-12-02'):
    db.execute('UPDATE manager_documents SET content=?, updated_at=? WHERE id=?', (content, when, ident))


class VersionTests(unittest.TestCase):
    def test_every_text_change_keeps_previous_text(self):
        db = make_db()
        add(db, 'strategy', 'strategy', 'v1')
        edit(db, 'strategy', 'v2')
        edit(db, 'strategy', 'v3')
        self.assertEqual(dl.version_number(db, 'strategy'), 2)
        self.assertEqual([r[2] for r in dl.versions(db, 'strategy')], ['v2', 'v1'])

    def test_moving_section_is_not_a_version(self):
        db = make_db()
        add(db, 'doc', 'plans', 'text')
        db.execute("UPDATE manager_documents SET kind='tasks' WHERE id='doc'")
        db.execute("UPDATE manager_documents SET content='text' WHERE id='doc'")
        self.assertEqual(dl.version_number(db, 'doc'), 0)

    def test_deleting_document_forgets_links_and_versions(self):
        db = make_db()
        add(db, 'strategy', 'strategy', 'v1')
        add(db, 'plan', 'plans', 'p')
        edit(db, 'strategy', 'v2')
        db.execute("DELETE FROM manager_documents WHERE id='strategy'")
        self.assertEqual(db.execute('SELECT COUNT(*) FROM document_links').fetchone()[0], 0)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM document_versions').fetchone()[0], 0)


class LinkTests(unittest.TestCase):
    def test_chain_links_to_newest_non_empty_upstream(self):
        db = make_db()
        self.assertEqual(add(db, 'strategy', 'strategy', 'S'), [])
        add(db, 'empty', 'strategy', '  ', when='2026-12-05')
        self.assertEqual(add(db, 'plan', 'plans', 'P'), ['strategy'])
        self.assertEqual(add(db, 'calendar', 'calendar', 'C'), ['plan'])
        self.assertEqual(add(db, 'tasks', 'tasks', 'T'), ['calendar'])
        self.assertEqual(add(db, 'report', 'analytics', 'A'), [])

    def test_calendar_without_plan_follows_strategy(self):
        db = make_db()
        add(db, 'strategy', 'strategy', 'S')
        self.assertEqual(add(db, 'calendar', 'calendar', 'C'), ['strategy'])

    def test_links_stay_inside_one_project(self):
        db = make_db()
        add(db, 'other', 'strategy', 'S', project='q')
        self.assertEqual(add(db, 'plan', 'plans', 'P'), [])
        with self.assertRaises(ValueError):
            dl.link(db, 'p', 'other', 'plan')

    def test_cycles_and_self_links_are_refused(self):
        db = make_db()
        add(db, 'strategy', 'strategy', 'S')
        add(db, 'plan', 'plans', 'P')
        with self.assertRaises(ValueError):
            dl.link(db, 'p', 'plan', 'strategy')
        with self.assertRaises(ValueError):
            dl.link(db, 'p', 'plan', 'plan')

    def test_parent_change_marks_child_and_sync_clears_it(self):
        db = make_db()
        add(db, 'strategy', 'strategy', 'Рубрики: Акции')
        add(db, 'plan', 'plans', 'План по рубрике Акции')
        self.assertEqual(dl.stale_links(db, 'p'), [])
        edit(db, 'strategy', 'Рубрики: Советы фармацевта')
        stale = dl.stale_parents_of(db, 'plan')
        self.assertEqual(len(stale), 1)
        self.assertIn('Стратегия', stale[0].reason())
        self.assertEqual(dl.parent_text_at_link(db, stale[0]), 'Рубрики: Акции')
        dl.mark_synced(db, 'strategy', 'plan')
        self.assertEqual(dl.stale_links(db, 'p'), [])

    def test_accepted_child_update_marks_grandchildren(self):
        db = make_db()
        add(db, 'strategy', 'strategy', 'S1')
        add(db, 'plan', 'plans', 'P1')
        add(db, 'calendar', 'calendar', 'C1')
        edit(db, 'strategy', 'S2')
        self.assertEqual({s.child_id for s in dl.stale_links(db, 'p')}, {'plan'})
        edit(db, 'plan', 'P2')
        dl.mark_synced(db, 'strategy', 'plan')
        self.assertEqual({s.child_id for s in dl.stale_links(db, 'p')}, {'calendar'})

    def test_text_at_link_after_several_changes(self):
        db = make_db()
        add(db, 'strategy', 'strategy', 'S1')
        edit(db, 'strategy', 'S2')
        add(db, 'plan', 'plans', 'P')          # built on S2 (version 1)
        edit(db, 'strategy', 'S3')
        edit(db, 'strategy', 'S4')
        stale = dl.stale_parents_of(db, 'plan')[0]
        self.assertEqual(stale.changes, 2)
        self.assertEqual(dl.parent_text_at_link(db, stale), 'S2')


class DiffTests(unittest.TestCase):
    OLD = 'Неделя 1\nПн: Акции\nСр: Акции\nПт: Отзывы\n'
    NEW = 'Неделя 1\nПн: Советы фармацевта\nСр: Советы фармацевта\nПт: Отзывы\nСб: Вопрос-ответ\n'

    def test_all_hunks_rebuild_new_text(self):
        hunks = ds.hunks(self.OLD, self.NEW)
        self.assertEqual(ds.apply_hunks(self.OLD, hunks), self.NEW)

    def test_selected_hunks_only(self):
        hunks = ds.hunks(self.OLD, self.NEW)
        self.assertEqual(len(hunks), 2)
        only_first = ds.apply_hunks(self.OLD, hunks[:1])
        self.assertIn('Советы фармацевта', only_first)
        self.assertNotIn('Вопрос-ответ', only_first)
        only_second = ds.apply_hunks(self.OLD, hunks[1:])
        self.assertIn('Пн: Акции', only_second)
        self.assertIn('Вопрос-ответ', only_second)

    def test_no_hunks_keeps_text(self):
        self.assertEqual(ds.apply_hunks(self.OLD, []), self.OLD)

    def test_hunk_html_escapes(self):
        html = ds.hunk_html(ds.hunks('a', '<b>x</b>')[0])
        self.assertIn('&lt;b&gt;', html)


class ProposalTests(unittest.TestCase):
    def call(self, reply):
        seen = {}

        def fake(model, messages):
            seen['model'] = model
            seen['payload'] = json.loads(messages[1]['content'])
            return {'message': {'content': reply}}
        return fake, seen

    def test_payload_contains_before_after_rules_and_child(self):
        fake, seen = self.call('{"content": "Новый план", "summary": "Рубрика заменена"}')
        result = ds.propose_update(child_title='План', child_content='Старый план', parent_title='Стратегия',
                                   parent_before='Акции', parent_after='Советы', model='m',
                                   rules=['без медицинских обещаний'], call=fake)
        self.assertEqual(result, {'content': 'Новый план', 'summary': 'Рубрика заменена'})
        payload = seen['payload']
        self.assertEqual(payload['parent']['before'], 'Акции')
        self.assertEqual(payload['parent']['after'], 'Советы')
        self.assertIn('-Акции', payload['parent']['changes'])
        self.assertEqual(payload['project_rules'], ['без медицинских обещаний'])
        self.assertEqual(payload['child']['content'], 'Старый план')

    def test_bad_replies_are_errors(self):
        for reply in ('нет json', '{"content": ""}', '{"content": 5}'):
            fake, _ = self.call(reply)
            with self.assertRaises(ds.SyncError):
                ds.propose_update(child_title='a', child_content='b', parent_title='c',
                                  parent_before='d', parent_after='e', model='m', call=fake)


GUI_SCRIPT = textwrap.dedent(r'''
    import json, sys
    from uuid import uuid4
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    import app as appmod
    import document_sync as ds
    import document_links_ui as dui
    qapp = QApplication.instance() or QApplication([])
    studio = appmod.Studio()
    out = {}
    pid = studio.core.projects.create(appmod.storage_base(), 'Аптека', 'Аптека', 'Сеть аптек', appmod.now())
    studio.refresh_projects(pid)
    noop = lambda *a, **k: None
    s_id, p_id = uuid4().hex, uuid4().hex
    studio.core.create_document(noop, project_id=pid, document_id=s_id, kind='strategy',
                                title='Стратегия', content='Рубрики: Акции\n', created_at=appmod.now())
    studio.core.create_document(noop, project_id=pid, document_id=p_id, kind='plans',
                                title='План', content='Пн: Акции\nПт: Отзывы\n', created_at=appmod.now())
    out['links'] = studio.db.execute('SELECT parent_id=?, child_id=? FROM document_links', (s_id, p_id)).fetchall()
    # Owner edits the strategy through the normal save path.
    studio.save_manager_document(doc_id_override=s_id, title_override='Стратегия',
                                 content_override='Рубрики: Советы фармацевта\n')
    studio.show_section('plans')
    row = studio.document_ids.index(p_id)
    studio.document_list.setCurrentRow(row)
    studio.open_document(row)
    out['bar_visible'] = not studio.linked_docs.bar.isHidden()
    out['bar_text'] = studio.linked_docs.bar_label.text()
    out['list_mark'] = studio.document_list.item(row).text()
    # The assistant proposes two changes; the owner keeps only the first.
    ds.propose_update = lambda **kw: {'content': 'Пн: Советы фармацевта\nПт: Отзывы\nСб: Вопрос-ответ\n',
                                      'summary': 'Рубрика заменена'}
    def fake_exec(self):
        out['hunks'] = len(self.boxes)
        self.boxes[1][0].setChecked(False)
        return QDialog.DialogCode.Accepted
    dui.ProposalDialog.exec = fake_exec
    studio.linked_docs.propose()
    worker = studio.linked_docs.worker
    worker.wait(10000)
    for _ in range(50):
        qapp.processEvents()
    out['saved'] = studio.core.data.document(pid, p_id)[2]
    out['editor'] = studio.document_editor.toPlainText()
    out['bar_after'] = not studio.linked_docs.bar.isHidden()
    out['list_after'] = studio.document_list.item(row).text()
    out['plan_versions'] = [v[2] for v in __import__('document_links').versions(studio.db, p_id)]
    print('RESULT' + json.dumps(out, ensure_ascii=False))
    studio.close()
''')


class StudioWiringTests(unittest.TestCase):
    def test_real_window_marks_proposes_and_saves_selected_changes(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, AI_SMM_TEST_ROOT=home, QT_QPA_PLATFORM='offscreen',
                       AI_SMM_DISABLE_KEYRING='1', ANTHROPIC_API_KEY='')
            proc = subprocess.run([sys.executable, '-c', GUI_SCRIPT], cwd=str(HERE), env=env,
                                  capture_output=True, text=True, timeout=240)
        line = [l for l in proc.stdout.splitlines() if l.startswith('RESULT')]
        self.assertTrue(line, proc.stdout[-2000:] + proc.stderr[-4000:])
        out = json.loads(line[0][6:])
        self.assertEqual(out['links'], [[1, 1]])
        self.assertTrue(out['bar_visible'])
        self.assertIn('изменён исходный документ «Стратегия» (Стратегия)', out['bar_text'])
        self.assertTrue(out['list_mark'].startswith('⚠ '))
        self.assertEqual(out['hunks'], 2)
        self.assertEqual(out['saved'], 'Пн: Советы фармацевта\nПт: Отзывы\n')
        self.assertEqual(out['editor'], out['saved'])
        self.assertFalse(out['bar_after'])
        self.assertFalse(out['list_after'].startswith('⚠'))
        self.assertEqual(out['plan_versions'], ['Пн: Акции\nПт: Отзывы\n'])


if __name__ == '__main__':
    unittest.main()
