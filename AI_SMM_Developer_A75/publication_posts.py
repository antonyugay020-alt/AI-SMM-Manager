"""Posts of a content plan as publication units (stage 9).

Qt-free.  The content plan document stays the single source (decision Q25):
its table is read here into ``PlanPost`` objects, and the ``hashtags`` field
(decision Q8) is written back into the same table, in its own «Хэштеги»
column, so every view and export shows it.

A post is identified by the plan and its slot: ``<document id>:<slot>#<n>``,
where the slot is the «Неделя/день» or «Дата» cell and ``n`` counts posts with
the same slot.  Editing a topic or caption keeps the identity, so media links
and «Опубликовано» marks stay with the post.

Generated plans name slots as «1/Пн» (week/day).  Their calendar date is the
plan's start Monday plus the week and day; the owner can change the start in
the publication panel.  A plan with real dates uses them as they are.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import document_model as dm
import hashtags as ht

WEEKDAYS = ('пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс')
_SLOT = re.compile(r'^\s*(\d{1,2})\s*[/.\-]\s*(пн|вт|ср|чт|пт|сб|вс)\w*', re.I)
_SLOT_WEEK_WORD = re.compile(r'недел\w*\s*(\d{1,2})\D+(пн|вт|ср|чт|пт|сб|вс)', re.I)
HASHTAG_HEADER = 'Хэштеги'

VIDEO_FORMATS = ('reels', 'рилс', 'видео', 'video', 'ролик', 'клип')
STORY_FORMATS = ('stories', 'сторис', 'истори')
IMAGE_FORMATS = ('карусел', 'пост', 'лента', 'фото', 'изображен', 'картин', 'carousel', 'photo', 'image')


@dataclass
class PlanPost:
    key: str
    document_id: str
    row: int                 # index in the table rows
    slot: str                # the raw date / week-day cell
    day: date | None
    format: str
    topic: str
    caption: str
    cta: str
    hashtags: list = field(default_factory=list)

    @property
    def media_kind(self) -> str:
        """'video', 'image' or 'any' (stories take either)."""
        return media_kind(self.format)

    def as_dict(self) -> dict:
        return {'key': self.key, 'document_id': self.document_id, 'slot': self.slot,
                'day': self.day.isoformat() if self.day else '', 'format': self.format,
                'topic': self.topic, 'caption': self.caption, 'cta': self.cta,
                'hashtags': list(self.hashtags)}


def media_kind(fmt: str) -> str:
    s = str(fmt or '').casefold()
    if any(w in s for w in STORY_FORMATS):
        return 'any'
    if any(w in s for w in VIDEO_FORMATS):
        return 'video'
    if any(w in s for w in IMAGE_FORMATS):
        return 'image'
    return 'any'


def short_format(fmt: str) -> str:
    """'Instagram, Reels' → 'Reels': the part after the platform."""
    parts = [p.strip() for p in str(fmt or '').split(',') if p.strip()]
    return parts[-1] if parts else ''


def plan_table(text: str) -> dm.Table | None:
    """The table of posts: it has a topic column and a date or slot column."""
    for table in dm.tables(text):
        if (table.column('тема', 'рубрик', 'topic', 'заголов', 'идея') is not None
                and table.column('дата', 'день', 'date', 'недел', 'слот', 'slot') is not None):
            return table
    return None


def _columns(table: dm.Table) -> dict:
    return {
        'when': table.column('дата', 'date', 'недел', 'день', 'слот', 'slot'),
        'format': table.column('формат', 'тип', 'format'),
        'topic': table.column('тема', 'рубрик', 'topic', 'заголов', 'идея'),
        'caption': table.column('текст', 'подпис', 'caption', 'описан'),
        'cta': table.column('cta', 'призыв'),
        'hashtags': table.column('хэштег', 'хештег', 'hashtag'),
    }


def slot_date(slot: str, start: date | None) -> date | None:
    """«1/Пн» with the plan start (a Monday) → the calendar date."""
    if start is None:
        return None
    m = _SLOT.match(str(slot or '')) or _SLOT_WEEK_WORD.search(str(slot or ''))
    if not m:
        return None
    week, day = int(m[1]), WEEKDAYS.index(m[2].casefold()[:2])
    if week < 1:
        return None
    monday = start - timedelta(days=start.weekday())
    return monday + timedelta(weeks=week - 1, days=day)


def is_week_slot(slot: str) -> bool:
    return bool(_SLOT.match(str(slot or '')) or _SLOT_WEEK_WORD.search(str(slot or '')))


def default_start(created_at: str | None) -> date:
    """The Monday after the plan was created (today when unknown)."""
    try:
        base = datetime.fromisoformat(str(created_at)).date()
    except (TypeError, ValueError):
        base = date.today()
    return base + timedelta(days=7 - base.weekday())


def read_posts(document_id: str, text: str, *, start: date | None = None) -> list[PlanPost]:
    table = plan_table(text)
    if table is None:
        return []
    col = _columns(table)
    posts, seen = [], {}
    for index, row in enumerate(table.rows):
        cell = lambda name: table.cell(row, col[name]).strip()
        slot, topic = cell('when'), cell('topic')
        if not slot and not topic:
            continue
        norm = re.sub(r'\s+', ' ', slot).casefold() or f'строка{index + 1}'
        seen[norm] = seen.get(norm, 0) + 1
        key = f'{document_id}:{norm}#{seen[norm]}'
        day = dm.parse_date(slot) if not is_week_slot(slot) else slot_date(slot, start)
        posts.append(PlanPost(key, document_id, index, slot, day, cell('format'), topic,
                              _plain(cell('caption')), _plain(cell('cta')), ht.parse_tags(cell('hashtags'))))
    return posts


def _plain(text: str) -> str:
    """Markdown table cells keep line breaks as <br>; give plain text back."""
    return re.sub(r'\s*<br\s*/?>\s*', '\n', str(text or ''), flags=re.I).strip()


def set_hashtags(text: str, post: PlanPost, tags) -> str:
    """Write the post's hashtags into the plan table (adding the column once)."""
    table = plan_table(text)
    if table is None or post.row >= len(table.rows):
        raise ValueError('Пост не найден в таблице контент-плана')
    col = _columns(table)
    current = read_posts(post.document_id, text)
    if not any(p.key == post.key and p.row == post.row for p in current):
        raise ValueError('Таблица контент-плана изменилась; обновите список постов')
    header = list(table.header)
    rows = [list(r) for r in table.rows]
    index = col['hashtags']
    if index is None:
        header.append(HASHTAG_HEADER)
        rows = [r + [''] for r in rows]
        index = len(header) - 1
    rows[post.row][index] = ht.format_tags(ht.combine((), tags))
    return dm.replace_table(text, table, header, rows)


# --------------------------------------------------------------------------
# Plan start dates chosen by the owner
# --------------------------------------------------------------------------

def _ensure(db):
    db.execute('CREATE TABLE IF NOT EXISTS content_plan_starts(project_id TEXT NOT NULL,'
               'document_id TEXT NOT NULL,start_date TEXT NOT NULL,updated_at TEXT NOT NULL,'
               'PRIMARY KEY(project_id,document_id),'
               'FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE)')


install = _ensure


def plan_start(db, project_id, document_id, created_at=None) -> date:
    _ensure(db)
    row = db.execute('SELECT start_date FROM content_plan_starts WHERE project_id=? AND document_id=?',
                     (project_id, document_id)).fetchone()
    if row:
        try:
            return date.fromisoformat(row[0])
        except ValueError:
            pass
    return default_start(created_at)


def set_plan_start(db, project_id, document_id, start: date) -> date:
    monday = start - timedelta(days=start.weekday())
    _ensure(db)
    with db:
        db.execute('INSERT OR REPLACE INTO content_plan_starts VALUES(?,?,?,?)',
                   (project_id, document_id, monday.isoformat(), time.strftime('%Y-%m-%dT%H:%M:%S')))
    return monday


def plan_posts(db, project_id, document_id) -> list[PlanPost]:
    """Posts of one content plan of ``project_id`` with resolved dates."""
    row = db.execute('SELECT content,created_at FROM manager_documents WHERE project_id=? AND id=? '
                     "AND kind='calendar'", (project_id, document_id)).fetchone()
    if row is None:
        return []
    return read_posts(document_id, row[0], start=plan_start(db, project_id, document_id, row[1]))


def content_plans(db, project_id) -> list[tuple]:
    """(id, title) of the project's content plans, newest first."""
    return db.execute("SELECT id,title FROM manager_documents WHERE project_id=? AND kind='calendar' "
                      'ORDER BY updated_at DESC,rowid DESC', (project_id,)).fetchall()
