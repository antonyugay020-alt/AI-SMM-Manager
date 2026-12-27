"""Review remarks kept with a saved document (owner decision for rc6, Q11).

When the editorial reviewers still have remarks after the bounded revision
rounds, the draft is saved anyway and the remarks are kept next to the
document. The document view shows them in a yellow bar with a button that sends
a targeted revision request to the assistant. The owner decides; nothing is
hidden and nothing is silently accepted as "checked".
"""
import json
from datetime import datetime, timezone

MAX_REMARKS = 8
REVISION_PREFIX = 'Доработай документ'


def install(db):
    db.execute('CREATE TABLE IF NOT EXISTS document_review_remarks('
               'document_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, '
               'remarks_json TEXT NOT NULL, created_at TEXT NOT NULL)')


def summarize(review):
    """Short human-readable reasons from a quality review dict (deduplicated)."""
    review = review if isinstance(review, dict) else {}
    out = []
    for item in review.get('issues') or []:
        if isinstance(item, dict):
            text = str(item.get('reason') or '').strip()
            # Internal adjudication suffixes are not useful to the owner.
            for marker in (' Дополнительная сверка источника:', ' Сверка не завершена:',
                           ' Сверка источника не завершена:', ' Утверждение не подтверждено:'):
                if marker in text and text.index(marker) > 20:
                    text = text[:text.index(marker)].strip()
            if text and text not in out:
                out.append(text)
    if not out:
        reason = str(review.get('reason') or '').strip()
        if reason:
            out.append(reason)
    return [r[:400] for r in out[:MAX_REMARKS]]


def can_save_with_remarks(draft, review):
    """A non-empty draft whose review ran is saved with remarks, not dropped."""
    if not isinstance(draft, str) or len(draft.strip()) < 40:
        return False
    review = review if isinstance(review, dict) else {}
    if review.get('execution_error') and not review.get('completed_dimensions'):
        return False  # The review never ran: nothing to show, keep the old path.
    return True


def record(db, project_id, document_id, remarks):
    install(db)
    if not remarks:
        clear(db, document_id)
        return
    db.execute('INSERT OR REPLACE INTO document_review_remarks VALUES (?,?,?,?)',
               (document_id, project_id, json.dumps(list(remarks), ensure_ascii=False),
                datetime.now(timezone.utc).isoformat()))


def get(db, document_id):
    if not document_id:
        return []
    install(db)
    row = db.execute('SELECT remarks_json FROM document_review_remarks WHERE document_id=?',
                     (document_id,)).fetchone()
    if not row:
        return []
    try:
        value = json.loads(row[0])
    except ValueError:
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def clear(db, document_id):
    install(db)
    db.execute('DELETE FROM document_review_remarks WHERE document_id=?', (document_id,))


def chat_note(remarks):
    lines = '\n'.join('- ' + r for r in remarks)
    if any(str(r).startswith('Не проверено независимым редактором') for r in remarks):
        return ('⚠ Документ сохранён без независимой проверки (локальный режим):\n' + lines)
    return ('⚠ Документ сохранён с замечаниями проверки (после доработки они остались):\n'
            + lines + '\n\nОткройте документ и нажмите «Доработать» на жёлтой плашке, '
            'или поправьте текст сами.')


def revision_request(title, remarks):
    lines = '\n'.join('- ' + r for r in remarks)
    return (f'{REVISION_PREFIX} «{title}» по замечаниям проверки, остальное не меняй:\n{lines}')


class RemarksBar:
    """Yellow bar above an open document with its remaining review remarks."""

    def __init__(self, studio, detail_layout, index=2):
        from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout
        self.studio = studio
        self.document_id = None
        self.remarks = []
        self.bar = QFrame()
        self.bar.setStyleSheet('QFrame { background:#fff4ce; border:1px solid #e0c46c; border-radius:6px; }'
                               ' QLabel { color:#4a3b00; border:none; }'
                               ' QToolButton { color:#4a3b00; border:none; background:transparent; }')
        outer = QVBoxLayout(self.bar)
        outer.setContentsMargins(10, 6, 10, 6)
        outer.setSpacing(4)
        # 1.3: one line across the full width; the remarks open on demand.
        header = QHBoxLayout()
        self.title = QLabel()
        header.addWidget(self.title)
        self.toggle = QToolButton()
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self._toggled)
        header.addWidget(self.toggle)
        header.addStretch(1)
        self.revise_button = QPushButton('Доработать')
        self.revise_button.setToolTip('Доработать документ по этим замечаниям: AI создаст новую редакцию')
        self.revise_button.clicked.connect(self.revise)
        header.addWidget(self.revise_button)
        self.dismiss_button = QPushButton('Принять')
        self.dismiss_button.setToolTip('Принять как есть и убрать замечания: документ вас устраивает')
        self.dismiss_button.clicked.connect(self.dismiss)
        header.addWidget(self.dismiss_button)
        outer.addLayout(header)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.hide()
        outer.addWidget(self.label)
        self.bar.hide()
        detail_layout.insertWidget(index, self.bar)

    def _toggled(self, shown):
        self.label.setVisible(shown)
        self.toggle.setText('Скрыть ▴' if shown else 'Показать ▾')

    def refresh(self, document_id):
        self.document_id = document_id
        try:
            self.remarks = get(self.studio.db, document_id)
        except Exception:
            self.remarks = []
        if not self.remarks:
            self.bar.hide()
            return
        count = len(self.remarks)
        self.title.setText(f'⚠ Замечаний: {count}')
        self.title.setToolTip('Замечания независимой проверки, которые остались после доработки')
        self.label.setText('\n'.join('• ' + r for r in self.remarks))
        self.toggle.setChecked(False)
        self._toggled(False)
        self.bar.show()

    def dismiss(self):
        if self.document_id:
            clear(self.studio.db, self.document_id)
            self.studio.db.commit()
        self.refresh(self.document_id)

    def revise(self):
        if not self.document_id or not self.remarks:
            return
        record_ = self.studio.core.data.document(self.studio.current_project, self.document_id)
        title = record_[1] if record_ else 'документ'
        self.studio.message.setPlainText(revision_request(title, self.remarks))
        self.studio.send_message()
