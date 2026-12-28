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
    table: int = 0           # which post table of the plan (a plan written by weeks has one per week)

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


def plan_tables(text: str) -> list:
    """Tables of posts: each has a topic column and a date or slot column. A plan extended by
    weeks has one table per week (owner run 1.3-rc2: only week 1 was read, so a week later
    «Что дальше» said the plan had nothing ahead)."""
    return [table for table in dm.tables(text)
            if table.column('тема', 'рубрик', 'topic', 'заголов', 'идея') is not None
            and table.column('дата', 'день', 'date', 'недел', 'слот', 'slot') is not None]


def plan_table(text: str) -> dm.Table | None:
    """The first table of posts."""
    found = plan_tables(text)
    return found[0] if found else None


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


_DAY_N = re.compile(r'^\s*(?:день|day)\s*(\d{1,2})\b', re.I)


def relative_day(slot: str, day_one: date | None) -> date | None:
    """«День 3» of a plan whose day 1 is ``day_one`` (owner run 21.12.2026:
    «День 1 (завтра)»)."""
    m = _DAY_N.match(str(slot or ''))
    if not m or day_one is None or not 1 <= int(m[1]) <= 62:
        return None
    return day_one + timedelta(days=int(m[1]) - 1)


def is_week_slot(slot: str) -> bool:
    return bool(_SLOT.match(str(slot or '')) or _SLOT_WEEK_WORD.search(str(slot or '')))


def default_start(created_at: str | None) -> date:
    """The Monday after the plan was created (today when unknown)."""
    try:
        base = datetime.fromisoformat(str(created_at)).date()
    except (TypeError, ValueError):
        base = date.today()
    return base + timedelta(days=7 - base.weekday())


def read_posts(document_id: str, text: str, *, start: date | None = None,
               day_one: date | None = None) -> list[PlanPost]:
    tables = plan_tables(text)
    if not tables:
        return _block_posts(document_id, text, start=start, day_one=day_one)
    posts, seen, line = [], {}, 0
    for number, table in enumerate(tables):
        col = _columns(table)
        for index, row in enumerate(table.rows):
            line += 1
            cell = lambda name: table.cell(row, col[name]).strip()
            slot, topic = cell('when'), cell('topic')
            if not slot and not topic:
                continue
            norm = re.sub(r'\s+', ' ', slot).casefold() or f'строка{line}'
            seen[norm] = seen.get(norm, 0) + 1
            key = f'{document_id}:{norm}#{seen[norm]}'
            if is_week_slot(slot):
                day = slot_date(slot, start)
            else:
                day = dm.parse_date(slot) or relative_day(slot, day_one or start)
            posts.append(PlanPost(key, document_id, index, slot, day, cell('format'), topic,
                                  _plain(cell('caption')), _plain(cell('cta')), ht.parse_tags(cell('hashtags')),
                                  table=number))
    if len(tables) == 1:
        _fill_from_details(posts, text)   # numbered post blocks below one table (row N ↔ block N)
    return posts


_BLOCK = re.compile(r'^\s*(\d{1,2})[.)]\s+\S', re.M)
_LABELS = {'caption': r'подпись|текст поста|caption',
           'cta': r'cta|призыв(?:\s+к\s+действию)?',
           'hashtags': r'х[эе]штеги|hashtags'}
_LABEL_LINE = re.compile(r'^\s*[*_]*\s*(' + '|'.join(_LABELS.values()) + r')\s*[*_]*\s*[:—-]\s*', re.I | re.M)


def _fill_from_details(posts, text):
    """A plan may keep only day/format/topic in its table and write each
    post below as a numbered block «1. … Подпись: … CTA: … Хэштеги: …»
    (owner run 21.12.2026). Empty cells take the text of block N for row N."""
    starts = [(int(m[1]), m.start()) for m in _BLOCK.finditer(text)]
    if not starts:
        return
    blocks = {}
    for i, (number, at) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else len(text)
        blocks.setdefault(number, text[at:end])
    for post in posts:
        block = blocks.get(post.row + 1)
        if not block:
            continue
        found = _labelled(block)
        if not post.caption and found.get('caption'):
            post.caption = found['caption']
        if not post.cta and found.get('cta'):
            post.cta = found['cta']
        if not post.hashtags and found.get('hashtags'):
            post.hashtags = ht.parse_tags(found['hashtags'])


def _labelled(block):
    marks = list(_LABEL_LINE.finditer(block))
    out = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(block)
        value = block[m.end():end].strip().strip('«»"').strip()
        label = m[1].casefold()
        for name, pattern in _LABELS.items():
            if re.fullmatch(pattern, label, re.I):
                out.setdefault(name, value)
    return out


def _plain(text: str) -> str:
    """Markdown table cells keep line breaks as <br>; give plain text back."""
    return re.sub(r'\s*<br\s*/?>\s*', '\n', str(text or ''), flags=re.I).strip()


def _block_posts(document_id, text, *, start=None, day_one=None) -> list[PlanPost]:
    """A plan without a table, written as «День N» blocks (owner rc11 run)."""
    posts, seen = [], {}
    for index, block in enumerate(dm.day_blocks(text)):
        f = block['fields']
        slot = block['header']
        norm = f'день {block["day"]}'
        seen[norm] = seen.get(norm, 0) + 1
        posts.append(PlanPost(f'{document_id}:{norm}#{seen[norm]}', document_id, index, slot,
                              relative_day(slot, day_one or start), f.get('format', ''),
                              f.get('topic') or f.get('rubric', ''), f.get('caption', ''), f.get('cta', ''),
                              ht.parse_tags(f.get('hashtags', ''))))
    return posts


def _set_block_hashtags(text: str, post: PlanPost, tags) -> str:
    blocks = dm.day_blocks(text)
    current = _block_posts(post.document_id, text)
    if post.row >= len(blocks) or not any(p.key == post.key and p.row == post.row for p in current):
        raise ValueError('Контент-план изменился; обновите список постов')
    block = blocks[post.row]
    body = text[block['start']:block['end']]
    line = f'{HASHTAG_HEADER}: ' + ht.format_tags(ht.combine((), tags))
    pattern = re.compile(r'^(\s*[-*•]?\s*[*_]*\s*)х[эе]штеги\s*[*_]*\s*:.*$', re.I | re.M)
    if pattern.search(body):
        body = pattern.sub(lambda m: m[1] + line, body, count=1)
    else:
        lines = body.rstrip('\n').split('\n')
        tail = body[len(body.rstrip('\n')):]
        body = '\n'.join(lines + [line]) + (tail or '\n')
    return text[:block['start']] + body + text[block['end']:]


def set_hashtags(text: str, post: PlanPost, tags) -> str:
    """Write the post's hashtags into the plan table (adding the column once)."""
    tables = plan_tables(text)
    if not tables:
        return _set_block_hashtags(text, post, tags)
    if post.table >= len(tables):
        raise ValueError('Таблица контент-плана изменилась; обновите список постов')
    table = tables[post.table]
    if post.row >= len(table.rows):
        raise ValueError('Пост не найден в таблице контент-плана')
    col = _columns(table)
    current = read_posts(post.document_id, text)
    if not any(p.key == post.key and p.row == post.row and p.table == post.table for p in current):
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
    return read_posts(document_id, row[0], start=plan_start(db, project_id, document_id, row[1]),
                      day_one=_chosen_start(db, project_id, document_id) or _next_day(row[1]))


def _chosen_start(db, project_id, document_id):
    _ensure(db)
    row = db.execute('SELECT start_date FROM content_plan_starts WHERE project_id=? AND document_id=?',
                     (project_id, document_id)).fetchone()
    try:
        return date.fromisoformat(row[0]) if row else None
    except ValueError:
        return None


def _next_day(created_at) -> date:
    """«День 1» of a generated plan is the day after it was written."""
    try:
        base = datetime.fromisoformat(str(created_at)).date()
    except (TypeError, ValueError):
        base = date.today()
    return base + timedelta(days=1)


def content_plans(db, project_id) -> list[tuple]:
    """(id, title) of the project's content plans, newest first."""
    return db.execute("SELECT id,title FROM manager_documents WHERE project_id=? AND kind='calendar' "
                      'ORDER BY updated_at DESC,rowid DESC', (project_id,)).fetchall()
