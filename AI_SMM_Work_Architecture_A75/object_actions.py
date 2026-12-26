"""Copy, duplicate and the project trash for documents (1.2, owner request 26.12.2026).

A deleted document keeps going through the verified-backup deletion of
ProjectControlRuntime (a ZIP of the whole project). In addition its row is kept
in ``trash_items`` for 30 days, so the owner can restore it with one click.
Document versions are not deleted with the document, so a document restored
under its own identity gets its version history back.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from uuid import uuid4

TRASH_DAYS = 30
KINDS = ('strategy', 'plans', 'calendar', 'tasks', 'analytics')
KIND_TITLES = {'strategy': 'Стратегии', 'plans': 'Планы и схемы', 'calendar': 'Контент-планы',
               'tasks': 'Задачи', 'analytics': 'Аналитика'}


def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


def install(db):
    db.execute('CREATE TABLE IF NOT EXISTS trash_items(id INTEGER PRIMARY KEY AUTOINCREMENT,'
               'project_id TEXT NOT NULL,kind TEXT NOT NULL,object_id TEXT NOT NULL,title TEXT NOT NULL,'
               'section TEXT NOT NULL,payload TEXT NOT NULL,deleted_at TEXT NOT NULL,backup TEXT)')


def _document_row(db, project_id, doc_id):
    row = db.execute('SELECT id,kind,title,content,created_at,updated_at FROM manager_documents '
                     'WHERE project_id=? AND id=?', (project_id, doc_id)).fetchone()
    if row is None:
        raise ValueError('Документ не найден в проекте')
    return dict(zip(('id', 'kind', 'title', 'content', 'created_at', 'updated_at'), row))


def copy_title(title, existing):
    """«План (копия)», «План (копия 2)» … not taken by another document."""
    base = re.sub(r'\s*\(копия(?: \d+)?\)$', '', str(title).strip()) or 'Документ'
    taken = {str(t).casefold() for t in existing}
    candidate = f'{base} (копия)'
    number = 2
    while candidate.casefold() in taken:
        candidate = f'{base} (копия {number})'
        number += 1
    return candidate


def copy_documents(core, exporter, source_project, doc_ids, *, target_project=None, kind=None):
    """Create copies of documents; returns the new identities in the same order.

    In the same project a copy gets «(копия)» in its title; in another project the
    title is kept unless a document with that title already exists there.
    """
    db = core.db
    target = target_project or source_project
    created = []
    for doc_id in doc_ids:
        row = _document_row(db, source_project, doc_id)
        new_kind = kind if kind in KINDS else row['kind']
        titles = [t for (t,) in db.execute('SELECT title FROM manager_documents WHERE project_id=?', (target,))]
        title = row['title']
        if target == source_project or title.casefold() in {t.casefold() for t in titles}:
            title = copy_title(title, titles)
        new_id = uuid4().hex
        core.create_document(exporter, project_id=target, document_id=new_id, kind=new_kind,
                             title=title, content=row['content'], created_at=_now())
        created.append(new_id)
    return created


def snapshot_documents(db, project_id, doc_ids):
    """Rows to keep in the trash; read before the deletion."""
    return [_document_row(db, project_id, ident) for ident in dict.fromkeys(doc_ids)]


def remember(db, project_id, rows, backup):
    """Put deleted document rows into the trash (after the verified deletion)."""
    install(db)
    stamp = _now()
    with db:
        for row in rows:
            db.execute('INSERT INTO trash_items(project_id,kind,object_id,title,section,payload,deleted_at,backup) '
                       "VALUES(?,'document',?,?,?,?,?,?)",
                       (project_id, row['id'], row['title'], row['kind'],
                        json.dumps(row, ensure_ascii=False), stamp, str(backup)))


def trash_documents(core, project_id, doc_ids):
    """Delete documents with the verified backup and keep them in the trash."""
    install(core.db)
    ids = tuple(dict.fromkeys(doc_ids))
    rows = snapshot_documents(core.db, project_id, ids)
    receipt = core.controls.backup_and_delete(project_id, 'documents', selected_ids=ids)
    remember(core.db, project_id, rows, receipt.backup)
    return receipt


def list_trash(db, project_id):
    install(db)
    rows = db.execute('SELECT id,kind,object_id,title,section,deleted_at FROM trash_items '
                      'WHERE project_id=? ORDER BY id DESC', (project_id,))
    return [dict(zip(('id', 'kind', 'object_id', 'title', 'section', 'deleted_at'), r)) for r in rows]


def restore(core, exporter, project_id, trash_id):
    """Put a document back; under its old identity when that is still free."""
    db = core.db
    install(db)
    row = db.execute("SELECT payload FROM trash_items WHERE project_id=? AND id=? AND kind='document'",
                     (project_id, trash_id)).fetchone()
    if row is None:
        raise ValueError('В корзине нет такого документа')
    doc = json.loads(row[0])
    ident = doc['id']
    if db.execute('SELECT 1 FROM manager_documents WHERE id=?', (ident,)).fetchone():
        ident = uuid4().hex
    titles = [t for (t,) in db.execute('SELECT title FROM manager_documents WHERE project_id=?', (project_id,))]
    title = doc['title'] if doc['title'].casefold() not in {t.casefold() for t in titles} else \
        f"{doc['title']} (восстановлен)"
    kind = doc['kind'] if doc['kind'] in KINDS else 'strategy'
    core.create_document(exporter, project_id=project_id, document_id=ident, kind=kind, title=title,
                         content=doc['content'], created_at=doc.get('created_at') or _now())
    with db:
        db.execute('DELETE FROM trash_items WHERE project_id=? AND id=?', (project_id, trash_id))
    return ident


def purge(db, project_id, trash_ids=None):
    """Remove items from the trash for good (all of the project's when trash_ids is None)."""
    install(db)
    with db:
        if trash_ids is None:
            rows = db.execute('SELECT object_id FROM trash_items WHERE project_id=?', (project_id,)).fetchall()
            db.execute('DELETE FROM trash_items WHERE project_id=?', (project_id,))
        else:
            rows = []
            for tid in trash_ids:
                found = db.execute('SELECT object_id FROM trash_items WHERE project_id=? AND id=?',
                                   (project_id, tid)).fetchone()
                if found:
                    rows.append(found)
                    db.execute('DELETE FROM trash_items WHERE project_id=? AND id=?', (project_id, tid))
        _drop_orphan_versions(db, project_id, [r[0] for r in rows])
    return len(rows)


def _drop_orphan_versions(db, project_id, doc_ids):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_versions'").fetchone():
        return
    for ident in doc_ids:
        if not db.execute('SELECT 1 FROM manager_documents WHERE id=?', (ident,)).fetchone():
            db.execute('DELETE FROM document_versions WHERE project_id=? AND document_id=?', (project_id, ident))


def purge_expired(db, *, days=TRASH_DAYS, now=None):
    """Forget items older than ``days``; the ZIP backups stay on disk."""
    install(db)
    limit = ((now or datetime.now()) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%S')
    old = db.execute('SELECT project_id,id FROM trash_items WHERE deleted_at<?', (limit,)).fetchall()
    for project_id, tid in old:
        purge(db, project_id, [tid])
    return len(old)
