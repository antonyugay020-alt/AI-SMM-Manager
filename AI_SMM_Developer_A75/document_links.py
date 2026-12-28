"""Linked project documents and their version history (decision Q21, stage 5).

* Every change of a document's text or title keeps the previous text in
  ``document_versions``.  A SQLite trigger does it, so every write path of the
  application (manual edit, AI result, relocation, restore) is covered inside
  the same transaction as the change itself.
* ``document_links`` says which document was built on which: strategy → plan →
  content plan → tasks.  A link remembers the parent's version it was based
  on; when the parent changes afterwards the child is *stale*.
* Nothing is rewritten automatically.  An update of a stale child is a
  proposal the owner accepts in full, in part or not at all
  (see ``document_sync``); accepting it moves the link to the parent's current
  version, and the change in turn marks the child's own children stale.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

# Which section a new document of each kind is built on, in order of
# preference: a content plan follows the newest plan, or the strategy when
# the project has no plan yet.
UPSTREAM = {
    'plans': ('strategy',),
    'calendar': ('plans', 'strategy'),
    'tasks': ('calendar', 'plans'),
    'analytics': (),
    'strategy': (),
    'library': (),
}
KIND_TITLES = {'strategy': 'Стратегия', 'plans': 'План и схема', 'calendar': 'Контент-план',
               'tasks': 'Задачи', 'analytics': 'Аналитика', 'library': 'Справочный материал'}


def _now():
    return datetime.now(timezone.utc).isoformat()


def install(db) -> None:
    """Create tables and triggers; safe to call on every start."""
    db.execute('''CREATE TABLE IF NOT EXISTS document_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL,
        document_id TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
        content TEXT NOT NULL, saved_at TEXT NOT NULL, replaced_at TEXT NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS document_versions_doc ON document_versions(document_id, id)')
    db.execute('''CREATE TABLE IF NOT EXISTS document_links (
        project_id TEXT NOT NULL, parent_id TEXT NOT NULL, child_id TEXT NOT NULL,
        parent_version INTEGER NOT NULL, origin TEXT NOT NULL DEFAULT 'auto',
        created_at TEXT NOT NULL, synced_at TEXT NOT NULL,
        PRIMARY KEY(parent_id, child_id))''')
    db.execute('CREATE INDEX IF NOT EXISTS document_links_child ON document_links(child_id)')
    # The previous text is kept only when text or title really change: moving
    # a document to another section is not a new version.
    db.execute('''CREATE TRIGGER IF NOT EXISTS document_versions_keep
        AFTER UPDATE OF content, title ON manager_documents
        WHEN OLD.content IS NOT NEW.content OR OLD.title IS NOT NEW.title
        BEGIN
            INSERT INTO document_versions(project_id, document_id, kind, title, content, saved_at, replaced_at)
            VALUES (OLD.project_id, OLD.id, OLD.kind, OLD.title, OLD.content, OLD.updated_at, NEW.updated_at);
        END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS document_links_forget
        AFTER DELETE ON manager_documents
        BEGIN
            DELETE FROM document_links WHERE parent_id = OLD.id OR child_id = OLD.id;
            DELETE FROM document_versions WHERE document_id = OLD.id;
        END''')


def version_number(db, document_id) -> int:
    """How many times the document's text has changed (0 for a new one)."""
    return db.execute('SELECT COUNT(*) FROM document_versions WHERE document_id=?',
                      (document_id,)).fetchone()[0]


def link(db, project_id, parent_id, child_id, *, origin='manual') -> bool:
    if parent_id == child_id:
        raise ValueError('Документ не может зависеть от самого себя')
    if _reaches(db, child_id, parent_id):
        raise ValueError('Такая связь образует замкнутый круг')
    rows = db.execute('SELECT id FROM manager_documents WHERE project_id=? AND id IN (?,?)',
                      (project_id, parent_id, child_id)).fetchall()
    if len(rows) != 2:
        raise ValueError('Оба документа должны быть в одном проекте')
    stamp = _now()
    cur = db.execute('''INSERT OR IGNORE INTO document_links
        (project_id, parent_id, child_id, parent_version, origin, created_at, synced_at)
        VALUES (?,?,?,?,?,?,?)''',
        (project_id, parent_id, child_id, version_number(db, parent_id), origin, stamp, stamp))
    return cur.rowcount == 1


def unlink(db, parent_id, child_id) -> bool:
    return db.execute('DELETE FROM document_links WHERE parent_id=? AND child_id=?',
                      (parent_id, child_id)).rowcount == 1


def _reaches(db, start, target) -> bool:
    """True when ``target`` is ``start`` or one of its descendants."""
    seen, todo = set(), [start]
    while todo:
        node = todo.pop()
        if node == target:
            return True
        if node in seen:
            continue
        seen.add(node)
        todo.extend(r[0] for r in db.execute('SELECT child_id FROM document_links WHERE parent_id=?', (node,)))
    return False


def auto_link_new_document(db, project_id, document_id, kind) -> list[str]:
    """Link a new document to the newest non-empty document it is built on.

    Called by every path that creates a document, inside its transaction.
    Returns the ids of the parents (empty when nothing upstream exists).
    """
    for parent_kind in UPSTREAM.get(kind, ()):
        row = db.execute('''SELECT id FROM manager_documents
            WHERE project_id=? AND kind=? AND id<>? AND trim(content)<>''
            ORDER BY updated_at DESC, rowid DESC LIMIT 1''',
            (project_id, parent_kind, document_id)).fetchone()
        if row:
            link(db, project_id, row[0], document_id, origin='auto')
            return [row[0]]
    return []


@dataclass(frozen=True)
class StaleLink:
    parent_id: str
    parent_title: str
    parent_kind: str
    child_id: str
    child_title: str
    child_kind: str
    based_on_version: int
    current_version: int

    @property
    def changes(self) -> int:
        return self.current_version - self.based_on_version

    def reason(self) -> str:
        kind = KIND_TITLES.get(self.parent_kind, 'документ')
        times = '' if self.changes == 1 else f', изменений: {self.changes}'
        return f'изменён исходный документ «{self.parent_title}» ({kind}{times})'


def _stale_rows(db, where, args):
    return db.execute('''SELECT l.parent_id, p.title, p.kind, l.child_id, c.title, c.kind,
               l.parent_version,
               (SELECT COUNT(*) FROM document_versions v WHERE v.document_id = l.parent_id) AS current
        FROM document_links l
        JOIN manager_documents p ON p.id = l.parent_id
        JOIN manager_documents c ON c.id = l.child_id
        WHERE ''' + where + ''' AND l.parent_version <
              (SELECT COUNT(*) FROM document_versions v WHERE v.document_id = l.parent_id)
        ORDER BY c.updated_at''', args).fetchall()


def stale_links(db, project_id) -> list[StaleLink]:
    return [StaleLink(*row) for row in _stale_rows(db, 'l.project_id=?', (project_id,))]


def stale_parents_of(db, child_id) -> list[StaleLink]:
    return [StaleLink(*row) for row in _stale_rows(db, 'l.child_id=?', (child_id,))]


def links_of(db, document_id) -> dict:
    parents = db.execute('''SELECT d.id, d.kind, d.title, l.origin FROM document_links l
        JOIN manager_documents d ON d.id = l.parent_id WHERE l.child_id=? ORDER BY d.kind, d.title''',
        (document_id,)).fetchall()
    children = db.execute('''SELECT d.id, d.kind, d.title, l.origin FROM document_links l
        JOIN manager_documents d ON d.id = l.child_id WHERE l.parent_id=? ORDER BY d.kind, d.title''',
        (document_id,)).fetchall()
    return {'parents': parents, 'children': children}


def mark_synced(db, parent_id, child_id) -> None:
    """The child now matches the parent's current text (update accepted or
    the owner decided to keep the child as it is)."""
    db.execute('UPDATE document_links SET parent_version=?, synced_at=? WHERE parent_id=? AND child_id=?',
               (version_number(db, parent_id), _now(), parent_id, child_id))


def parent_text_at_link(db, link_row: StaleLink) -> str:
    """The parent's text as it was when the child was last in sync.

    Version rows hold the text *before* each change, so the text that was
    current at version ``n`` is the (n+1)-th stored version.
    """
    row = db.execute('''SELECT content FROM document_versions WHERE document_id=?
        ORDER BY id LIMIT 1 OFFSET ?''', (link_row.parent_id, link_row.based_on_version)).fetchone()
    if row is not None:
        return row[0]
    current = db.execute('SELECT content FROM manager_documents WHERE id=?', (link_row.parent_id,)).fetchone()
    return current[0] if current else ''


def versions(db, document_id) -> list[tuple]:
    """Stored versions, newest first: (version_id, title, content, saved_at, replaced_at)."""
    return db.execute('''SELECT id, title, content, saved_at, replaced_at FROM document_versions
        WHERE document_id=? ORDER BY id DESC''', (document_id,)).fetchall()
