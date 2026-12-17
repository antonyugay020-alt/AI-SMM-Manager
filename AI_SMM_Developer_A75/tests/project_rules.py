"""Правила проекта: требования и пожелания владельца (решение Q20).

Qt-free. Требования, услышанные в разговоре («без медицинских обещаний»),
сохраняются после подтверждения и дальше передаются во все тексты проекта как
подтверждённые сведения владельца.
"""
from __future__ import annotations

import time


def _ensure(db):
    db.execute('CREATE TABLE IF NOT EXISTS project_rules(id INTEGER PRIMARY KEY AUTOINCREMENT,'
               'project_id TEXT NOT NULL,text TEXT NOT NULL,source_turn TEXT,created_at TEXT NOT NULL,'
               'active INTEGER NOT NULL DEFAULT 1)')


def _clean(text):
    return ' '.join(str(text or '').split())[:500]


def list_rules(db, project_id, *, include_inactive=False):
    _ensure(db)
    sql = 'SELECT id,text,active,created_at FROM project_rules WHERE project_id=?'
    if not include_inactive:
        sql += ' AND active=1'
    return [{'id': r[0], 'text': r[1], 'active': bool(r[2]), 'created_at': r[3]}
            for r in db.execute(sql + ' ORDER BY id', (project_id,))]


def add_rules(db, project_id, texts, *, source_turn=None):
    """Store new rules; skip blanks and exact repeats (case-insensitive)."""
    _ensure(db)
    known = {r['text'].casefold() for r in list_rules(db, project_id)}
    added = []
    stamp = time.strftime('%Y-%m-%dT%H:%M:%S')
    with db:
        for raw in texts or []:
            text = _clean(raw)
            if not text or text.casefold() in known:
                continue
            db.execute('INSERT INTO project_rules(project_id,text,source_turn,created_at,active) '
                       'VALUES(?,?,?,?,1)', (project_id, text, source_turn, stamp))
            known.add(text.casefold())
            added.append(text)
    return added


def deactivate_rule(db, project_id, rule_id):
    _ensure(db)
    with db:
        db.execute('UPDATE project_rules SET active=0 WHERE project_id=? AND id=?', (project_id, rule_id))


def rules_material(db, project_id):
    """Entry for context['verified_project_materials'] or None."""
    rules = list_rules(db, project_id)
    if not rules:
        return None
    return {'source_type': 'project_rules', 'title': 'Правила и требования владельца проекта',
            'content': '\n'.join('— ' + r['text'] for r in rules), 'verified': True}
