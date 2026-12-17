"""Выбор моделей ассистента и согласие проекта на облако (решения Q10, Q18).

Qt-free. Данные проекта уходят в Claude только если:
1. задан ключ Anthropic (cloud_credentials);
2. владелец разрешил облако для этого проекта (таблица project_cloud_consent).
Иначе ассистент работает локально (Ollama) — без сети и без расходов.
"""
from __future__ import annotations

import time

AUTHOR_MODEL = 'anthropic/claude-sonnet-5-5'
REVIEWER_MODEL = 'anthropic/claude-haiku-5-5'
LOCAL_MODEL = 'qwen3:8b'


def _ensure(db):
    db.execute('CREATE TABLE IF NOT EXISTS project_cloud_consent(project_id TEXT PRIMARY KEY,'
               'provider TEXT NOT NULL,decision TEXT NOT NULL,decided_at TEXT NOT NULL)')


def cloud_consent(db, project_id):
    """'granted', 'denied' or None when the owner has not decided yet."""
    _ensure(db)
    row = db.execute('SELECT decision FROM project_cloud_consent WHERE project_id=? AND provider=?',
                     (project_id, 'anthropic')).fetchone()
    return row[0] if row else None


def set_cloud_consent(db, project_id, granted: bool):
    _ensure(db)
    with db:
        db.execute('INSERT OR REPLACE INTO project_cloud_consent(project_id,provider,decision,decided_at) '
                   'VALUES(?,?,?,?)', (project_id, 'anthropic', 'granted' if granted else 'denied',
                                       time.strftime('%Y-%m-%dT%H:%M:%S')))


def anthropic_key_present(environ=None) -> bool:
    from cloud_credentials import get_api_key
    return bool(get_api_key('anthropic', environ=environ))


def consent_needed(db, project_id, environ=None) -> bool:
    """Ask the owner once per project, and only when a Claude key exists."""
    return anthropic_key_present(environ) and cloud_consent(db, project_id) is None


def assistant_models(db, project_id, environ=None) -> dict:
    """Models for this project's turn; never sends data without consent."""
    from central_dialogue_transport import default_central_model
    cloud = anthropic_key_present(environ) and cloud_consent(db, project_id) == 'granted'
    if cloud:
        return {'cloud': True, 'central': AUTHOR_MODEL, 'author': AUTHOR_MODEL,
                'reviewer': REVIEWER_MODEL, 'extractor': REVIEWER_MODEL,
                'research': AUTHOR_MODEL.split('/', 1)[1], 'reason': 'claude_consented'}
    reason = 'no_anthropic_key' if not anthropic_key_present(environ) else (
        'cloud_denied' if cloud_consent(db, project_id) == 'denied' else 'consent_pending')
    return {'cloud': False, 'central': default_central_model(environ), 'author': LOCAL_MODEL,
            'reviewer': None, 'extractor': LOCAL_MODEL, 'research': None, 'reason': reason}
