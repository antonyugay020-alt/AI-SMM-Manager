"""Structured reading of a project document for its views (decision Q25).

The Markdown text stays the single source.  Every view (mind map, KPI and
stage tables, Gantt, content calendar, post grid, task board, storyboard,
charts) is computed from it, and edits made in a view are written back into
the same text, so a change in one view is visible in all of them.

Nothing is invented: a view shows only what the text contains.  When the
text has no suitable data the view says so.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

MONTHS = {
    'январ': 1, 'феврал': 2, 'март': 3, 'апрел': 4, 'ма': 5, 'июн': 6, 'июл': 7,
    'август': 8, 'сентябр': 9, 'октябр': 10, 'ноябр': 11, 'декабр': 12,
}
_HEADING = re.compile(r'^\s*(#{1,6})\s+(.*\S)\s*$')
_BULLET = re.compile(r'^(\s*)(?:[-*+•]|\d{1,2}[.)])\s+(.*\S)\s*$')
_SEPARATOR = re.compile(r'^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$')
_CHECK = re.compile(r'^(\s*[-*+]\s+)\[( |x|X)\]\s+(.*\S)\s*$')


# --------------------------------------------------------------------------
# Outline (mind map)
# --------------------------------------------------------------------------

@dataclass
class Node:
    text: str
    children: list = field(default_factory=list)

    def count(self) -> int:
        return 1 + sum(child.count() for child in self.children)


def _clean(text: str) -> str:
    return re.sub(r'\*\*|__|`', '', text).strip(' :')


def outline(text: str, title: str = '') -> Node:
    """Headings and bullet lists as a tree: the root is the document title."""
    root = Node(_clean(title) or 'Документ')
    stack = [(0, root)]  # (depth, node); headings use depth 1..6, bullets 10+indent
    for line in str(text or '').splitlines():
        if _is_table_line(line):
            continue
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if heading:
            depth = len(heading.group(1))
            label = heading.group(2)
        elif bullet:
            depth = 10 + len(bullet.group(1).replace('\t', '    ')) // 2
            label = bullet.group(2)
        else:
            continue
        label = _clean(re.sub(r'^\[( |x|X)\]\s+', '', label))
        if not label:
            continue
        while stack and stack[-1][0] >= depth:
            stack.pop()
        node = Node(label[:120])
        stack[-1][1].children.append(node)
        stack.append((depth, node))
    # A single top-level heading is the document's own title: it becomes the root.
    if len(root.children) == 1 and root.children[0].children:
        root = root.children[0]
    return root


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------

def _is_table_line(line: str) -> bool:
    s = line.strip()
    return s.startswith('|') and len(re.findall(r'(?<!\\)\|', s)) >= 2


def _bare_cells(line: str) -> list[str] | None:
    """Cells of a table row written without the outer pipes («Показатель | Месяц 1»).

    Owner run 1.1-rc5: Claude wrote the KPI table this way, and the «Цели и
    KPI» and «Графики» views stayed empty.  Only a spaced pipe counts, so a
    stray «|» in prose does not start a table."""
    s = line.strip()
    if not s or s.startswith('|') or not re.search(r'\s(?<!\\)\|\s', s):
        return None
    cells = [c.strip().replace('\\|', '|') for c in re.split(r'\s(?<!\\)\|\s', s)]
    return cells if len(cells) >= 2 and all(cells) else None


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith('|'):
        s = s[1:]
    if s.endswith('|'):
        s = s[:-1]
    return [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', s)]


@dataclass
class Table:
    header: list
    rows: list
    start: int   # first line index (header)
    end: int     # line index after the last row
    heading: str = ''

    def column(self, *names) -> int | None:
        """Index of the first column whose header contains one of ``names``."""
        lowered = [h.casefold() for h in self.header]
        for name in names:
            for index, head in enumerate(lowered):
                if name in head:
                    return index
        return None

    def cell(self, row, index) -> str:
        if index is None or index >= len(row):
            return ''
        return row[index]


def tables(text: str) -> list[Table]:
    lines = str(text or '').splitlines()
    found, i, heading = [], 0, ''
    while i < len(lines):
        h = _HEADING.match(lines[i])
        if h:
            heading = _clean(h.group(2))
        if (_is_table_line(lines[i]) and i + 1 < len(lines) and _SEPARATOR.match(lines[i + 1])):
            header = _cells(lines[i])
            j = i + 2
            rows = []
            while j < len(lines) and _is_table_line(lines[j]):
                row = _cells(lines[j])
                rows.append((row + [''] * len(header))[:len(header)])
                j += 1
            found.append(Table(header, rows, i, j, heading))
            i = j
            continue
        header = _bare_cells(lines[i])
        if header is not None:
            j = i + 1
            if j < len(lines) and _SEPARATOR.match(lines[j].strip().join('||')):
                j += 1
            rows = []
            while j < len(lines):
                row = _bare_cells(lines[j])
                if row is None or len(row) != len(header):
                    break
                rows.append(row)
                j += 1
            if len(rows) >= 2:
                found.append(Table(header, rows, i, j, heading))
                i = j
                continue
        i += 1
    return found


def render_table(header, rows) -> list[str]:
    esc = lambda v: str(v).replace('\n', ' ').strip().replace('|', '\\|')
    out = ['| ' + ' | '.join(esc(h) for h in header) + ' |',
           '| ' + ' | '.join('---' for _ in header) + ' |']
    out += ['| ' + ' | '.join(esc(c) for c in (list(r) + [''] * len(header))[:len(header)]) + ' |'
            for r in rows]
    return out


def replace_table(text: str, table: Table, header, rows) -> str:
    """Write an edited table back in place; the rest of the text is untouched."""
    lines = str(text).splitlines()
    lines[table.start:table.end] = render_table(header, rows)
    return '\n'.join(lines) + ('\n' if str(text).endswith('\n') else '')


def find_table(text: str, *names) -> Table | None:
    for table in tables(text):
        if table.column(*names) is not None:
            return table
    return None


# --------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------

def parse_date(value: str, default_year: int | None = None) -> date | None:
    s = str(value or '').strip().casefold()
    if not s:
        return None
    year = default_year or date.today().year
    m = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', s)
    if m:
        return _safe(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r'\b(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?\b', s)
    if m:
        y = int(m[3]) if m[3] else year
        y = y + 2000 if y < 100 else y
        return _safe(y, int(m[2]), int(m[1]))
    m = re.search(r'\b(\d{1,2})\s+([а-яё]+)(?:\s+(\d{4}))?', s)
    if m:
        for stem, month in MONTHS.items():
            if m[2].startswith(stem) and (stem != 'ма' or m[2].startswith(('мая', 'май'))):
                return _safe(int(m[3]) if m[3] else year, month, int(m[1]))
    return None


def parse_range(value: str, default_year: int | None = None) -> tuple[date | None, date | None]:
    """«01.12–15.12», «1–15 декабря», «2026-12-01 — 2026-12-15» or one date."""
    s = str(value or '').strip()
    m = re.match(r'^\s*(\d{1,2})\s*[–—-]\s*(\d{1,2})\s+([а-яёА-ЯЁ]+.*)$', s)
    if m:
        end = parse_date(f'{m[2]} {m[3]}', default_year)
        start = parse_date(f'{m[1]} {m[3]}', default_year)
        return start, end
    parts = re.split(r'\s*(?:[–—]|\s-\s|\bпо\b|\bдо\b)\s*', s)
    if len(parts) >= 2:
        start, end = parse_date(parts[0], default_year), parse_date(parts[-1], default_year)
        if start and end:
            return start, end
    one = parse_date(s, default_year)
    return one, one


_REL = re.compile(r'(?:^|\b)(дн[иья]|день|недел[яиь]|нед\.?)\s*(\d{1,3})(?:\s*[–—-]\s*(\d{1,3}))?', re.I)
_REL_AFTER = re.compile(r'(\d{1,3})(?:\s*[–—-]\s*(\d{1,3}))?\s*(?:-?й\s+)?(дн[иья]|день|недел[яиь])', re.I)


def parse_relative(value: str, anchor: date | None = None) -> tuple[date | None, date | None]:
    """«Дни 1–3», «День 5», «Неделя 2», «1–2 недели» counted from day 1 =
    ``anchor`` (today): launch plans often give relative terms (owner run
    21.12.2026)."""
    from datetime import timedelta
    s = str(value or '').strip()
    m = _REL.search(s)
    if m:
        unit, a, b = m[1], int(m[2]), int(m[3] or m[2])
    else:
        m = _REL_AFTER.search(s)
        if not m:
            return None, None
        a, b, unit = int(m[1]), int(m[2] or m[1]), m[3]
    if not 0 < a <= b <= 400:
        return None, None
    anchor = anchor or date.today()
    if unit.casefold().startswith('нед'):
        return anchor + timedelta(days=(a - 1) * 7), anchor + timedelta(days=b * 7 - 1)
    return anchor + timedelta(days=a - 1), anchor + timedelta(days=b - 1)


def _safe(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# Kind specific readings
# --------------------------------------------------------------------------

@dataclass
class Bar:
    name: str
    start: date
    end: date


def gantt(text: str) -> list[Bar]:
    """Stages with dates: a table (stage + start/end or period) or lines
    «Этап — 01.12–15.12»."""
    result = []
    for table in tables(text):
        name = table.column('этап', 'задач', 'работ', 'stage', 'наименован', 'что')
        start = table.column('начал', 'старт', 'start', 'с ')
        end = table.column('оконч', 'заверш', 'финиш', 'end', 'дедлайн', 'срок', 'по ')
        period = table.column('период', 'даты', 'сроки', 'когда')
        if name is None or (period is None and start is None and end is None):
            continue
        for row in table.rows:
            if period is not None:
                s, e = parse_range(table.cell(row, period))
            else:
                s = parse_date(table.cell(row, start)) if start is not None else None
                e = parse_date(table.cell(row, end)) if end is not None else None
                s, e = s or e, e or s
            if not (s and e):
                term = table.cell(row, period if period is not None else (end if end is not None else start))
                s, e = parse_relative(term)
            if s and e and table.cell(row, name):
                result.append(Bar(_clean(table.cell(row, name)), min(s, e), max(s, e)))
        if result:
            return result
    for line in str(text or '').splitlines():
        m = re.match(r'^\s*(?:[-*•]\s*|\d+[.)]\s*|#+\s*)?(.{3,80}?)\s*[—:-]\s*(.*\d.*)$', line)
        if not m:
            continue
        s, e = parse_range(m[2])
        if not (s and e):
            s, e = parse_relative(m[2])
        if s and e:
            result.append(Bar(_clean(m[1]), min(s, e), max(s, e)))
    return result


@dataclass
class Post:
    day: date | None
    when: str
    format: str
    topic: str
    caption: str
    extra: dict


# A plan written as «День N» blocks with labelled lines instead of a table
# (owner rc11 run, 21.12.2026): «День 1, завтра / Рубрика: … / Подпись: … / Хэштеги: …».
_DAY_HEADER = re.compile(r'^\s*(?:#{1,6}\s*)?[*_]*\s*((?:день|day)\s*(\d{1,2})\b[^\n]*?)\s*[*_]*\s*$', re.I | re.M)
_BLOCK_LABEL = re.compile(r'^\s*[-*•]?\s*[*_]*\s*([А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z ]{1,30}?)\s*[*_]*\s*:\s*(.+?)\s*$')
_LABEL_KEYS = (('format', ('формат', 'тип', 'format')),
               ('topic', ('тема', 'заголов', 'идея', 'topic')),
               ('rubric', ('рубрик',)),
               ('caption', ('подпис', 'текст поста', 'caption')),
               ('cta', ('призыв', 'cta')),
               ('hashtags', ('хэштег', 'хештег', 'hashtag')))
_FORMAT_WORDS = (('Reels', ('reels', 'рилс')), ('Карусель', ('карусел',)), ('Истории', ('истори', 'stories', 'сторис')),
                 ('Пост', ('пост',)))


def _unquote(value: str) -> str:
    value = value.strip()
    m = re.fullmatch(r'[«"](.*)[»"]\s*[.;]?', value, re.S)
    if m:
        return m[1].strip()
    return value.rstrip('.;').strip() if value.startswith('#') else value


def day_blocks(text: str) -> list[dict]:
    """Blocks that start with a «День N» line; each holds the header and its labelled lines."""
    text = str(text or '')
    heads = list(_DAY_HEADER.finditer(text))
    blocks = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[m.end():end]
        fields, labels = {}, {}
        for line in body.splitlines():
            lm = _BLOCK_LABEL.match(line)
            if not lm:
                continue
            label, value = lm[1].strip(), _unquote(lm[2])
            labels.setdefault(label, value)
            low = label.casefold()
            for key, words in _LABEL_KEYS:
                if any(low.startswith(w) for w in words):
                    fields.setdefault(key, value)
                    break
        if not fields.get('caption') and not fields.get('topic') and not fields.get('rubric'):
            continue  # a «День N» line in prose, not a post block
        header = m[1].strip().rstrip('.:')
        if not fields.get('format'):
            low = header.casefold()
            for name, words in _FORMAT_WORDS:
                if any(w in low for w in words):
                    fields['format'] = name
                    break
        blocks.append({'header': header, 'day': int(m[2]), 'start': m.start(), 'end': end,
                       'fields': fields, 'labels': labels})
    return blocks


def _block_posts(text: str) -> list['Post']:
    posts = []
    for block in day_blocks(text):
        f = block['fields']
        extra = {k: v for k, v in block['labels'].items()
                 if not any(k.casefold().startswith(w) for _, words in _LABEL_KEYS[:2] + _LABEL_KEYS[3:4]
                            for w in words)}
        posts.append(Post(None, block['header'], f.get('format', ''), f.get('topic') or f.get('rubric', ''),
                          f.get('caption', ''), extra))
    return posts


def content_posts(text: str) -> list[Post]:
    first = find_table(text, 'дата', 'день', 'date')
    if first is None:
        return _block_posts(text)
    # A plan written by weeks has one table per week (1.3-rc3): read every table of posts,
    # i.e. the first one with a date column and every later one that also has a topic or format.
    found = [t for t in tables(text) if t.start == first.start or (t.start > first.start
             and t.column('дата', 'день', 'date') is not None
             and (t.column('тема', 'рубрик', 'заголов', 'идея', 'topic') is not None
                  or t.column('формат', 'тип', 'format') is not None))]
    posts = []
    for table in found:
        when = table.column('дата', 'день', 'date')
        fmt = table.column('формат', 'тип', 'format')
        topic = table.column('тема', 'рубрик', 'заголов', 'идея', 'topic')
        caption = table.column('подпис', 'текст', 'caption', 'описан')
        for row in table.rows:
            raw = table.cell(row, when)
            extra = {table.header[i]: row[i] for i in range(len(row))
                     if i not in (when, fmt, topic, caption) and row[i]}
            posts.append(Post(parse_date(raw), raw, table.cell(row, fmt), table.cell(row, topic),
                              table.cell(row, caption), extra))
    return posts


STATUSES = ('К работе', 'В работе', 'Готово')
_STATUS_WORDS = {
    'К работе': ('к работе', 'todo', 'нов', 'запланир', 'не начат', 'ожида', 'план'),
    'В работе': ('в работе', 'in progress', 'делаем', 'выполня', 'начат'),
    'Готово': ('готов', 'done', 'выполнен', 'сделан', 'заверш', 'опубликов'),
}


def normalize_status(value: str) -> str:
    s = str(value or '').casefold().strip()
    for status in ('Готово', 'В работе', 'К работе'):
        if any(word in s for word in _STATUS_WORDS[status]):
            return status
    return 'К работе'


@dataclass
class TaskItem:
    title: str
    status: str
    due: date | None
    due_text: str
    line: int          # line index of a checklist item, or -1 for a table row
    row: int = -1      # row index inside the task table
    kind: str = ''     # 'numbered' for an item of a plain numbered list


def tasks(text: str) -> list[TaskItem]:
    table = find_table(text, 'статус', 'status', 'состояни')
    if table is not None:
        title = table.column('задач', 'назван', 'что', 'task', 'описан')
        if title is None:
            title = 0
        status = table.column('статус', 'status', 'состояни')
        due = table.column('срок', 'дедлайн', 'дата', 'due', 'до')
        return [TaskItem(table.cell(r, title), normalize_status(table.cell(r, status)),
                         parse_date(table.cell(r, due)), table.cell(r, due), -1, i)
                for i, r in enumerate(table.rows) if table.cell(r, title)]
    items = _checklist_tasks(text)
    return items or _numbered_tasks(text)


# Shooting tasks written as a numbered list «1. День 1 — Reels. …» with no status
# (owner rc11 run): each top-level item is a card «К работе».
_NUMBERED = re.compile(r'^(\d{1,2})[.)]\s+(\S.*)$')


def _numbered_tasks(text: str) -> list[TaskItem]:
    items = []
    for index, line in enumerate(str(text or '').splitlines()):
        m = _NUMBERED.match(line)
        if not m:
            continue
        label = m[2].strip()
        mark = _NUMBERED_MARK.search(label)
        status = {'в работе': 'В работе', 'готово': 'Готово'}.get(mark[1].casefold(), 'К работе') if mark else 'К работе'
        label = _NUMBERED_MARK.sub('', label).strip()
        title = re.split(r'(?<=[.!?])\s', label, maxsplit=1)[0] if len(label) > 90 else label
        topic = re.search(r'Тема\s*:\s*«([^»]+)»', label)
        if topic and topic[1] not in title:
            title = title.rstrip(' .') + ': ' + topic[1]
        due = re.match(r'(?:день|day)\s*\d{1,2}', label, re.I)
        items.append(TaskItem(_clean(title)[:160], status, None, due[0] if due else '', index, kind='numbered'))
    return items


_NUMBERED_MARK = re.compile(r'\s*\[(в работе|готово)\]\s*$', re.I)


def _checklist_tasks(text: str) -> list[TaskItem]:
    items = []
    for index, line in enumerate(str(text or '').splitlines()):
        m = _CHECK.match(line)
        if not m:
            continue
        label = m[3]
        due_match = re.search(r'\((?:до|срок)\s*([^)]+)\)', label, re.I)
        due_text = due_match[1] if due_match else ''
        status = 'Готово' if m[2] in 'xX' else ('В работе' if re.search(r'\(в работе\)', label, re.I) else 'К работе')
        clean = re.sub(r'\s*\((?:до|срок)[^)]*\)|\s*\(в работе\)', '', label, flags=re.I)
        items.append(TaskItem(_clean(clean), status, parse_date(due_text), due_text, index))
    return items


def set_task_status(text: str, item: TaskItem, status: str) -> str:
    """Write a new status of a board card back into the document text."""
    if status not in STATUSES:
        raise ValueError('Неизвестный статус')
    if item.kind == 'numbered':
        lines = str(text).splitlines()
        if item.line >= len(lines) or not _NUMBERED.match(lines[item.line]):
            raise ValueError('Список задач изменился')
        line = _NUMBERED_MARK.sub('', lines[item.line]).rstrip()
        if status != 'К работе':
            line += f' [{status.lower()}]'
        lines[item.line] = line
        return '\n'.join(lines) + ('\n' if str(text).endswith('\n') else '')
    if item.line < 0:
        table = find_table(text, 'статус', 'status', 'состояни')
        if table is None or item.row >= len(table.rows):
            raise ValueError('Таблица задач изменилась')
        col = table.column('статус', 'status', 'состояни')
        rows = [list(r) for r in table.rows]
        rows[item.row][col] = status
        return replace_table(text, table, table.header, rows)
    lines = str(text).splitlines()
    m = _CHECK.match(lines[item.line])
    if not m:
        raise ValueError('Список задач изменился')
    label = re.sub(r'\s*\(в работе\)', '', m[3], flags=re.I)
    mark = 'x' if status == 'Готово' else ' '
    if status == 'В работе':
        label += ' (в работе)'
    lines[item.line] = f'{m[1]}[{mark}] {label}'
    return '\n'.join(lines) + ('\n' if str(text).endswith('\n') else '')


def remove_task(text: str, item: TaskItem) -> str:
    """Delete a board card from the document text, with its indented detail lines."""
    if item.line < 0:
        table = find_table(text, 'статус', 'status', 'состояни')
        if table is None or item.row >= len(table.rows):
            raise ValueError('Таблица задач изменилась')
        rows = [list(r) for i, r in enumerate(table.rows) if i != item.row]
        return replace_table(text, table, table.header, rows)
    lines = str(text).splitlines()
    pattern = _NUMBERED if item.kind == 'numbered' else _CHECK
    if item.line >= len(lines) or not pattern.match(lines[item.line]):
        raise ValueError('Список задач изменился')
    end = item.line + 1
    while end < len(lines) and lines[end].strip() and lines[end][:1] in (' ', '\t') \
            and not _CHECK.match(lines[end]):
        end += 1
    del lines[item.line:end]
    return '\n'.join(lines) + ('\n' if str(text).endswith('\n') else '')


@dataclass
class Frame:
    number: str
    shot: str
    action: str
    text: str
    duration: str
    reference: str


def storyboard(text: str) -> list[Frame]:
    table = find_table(text, 'кадр', 'сцен', 'shot')
    if table is not None:
        num = table.column('№', 'кадр', 'сцен', 'shot')
        shot = table.column('план', 'ракурс', 'крупност', 'камер')
        action = table.column('действ', 'что в кадре', 'описан', 'сюжет', 'визуал')
        words = table.column('текст', 'реплик', 'звук', 'озвуч', 'титр')
        dur = table.column('длит', 'сек', 'хронометр', 'time')
        ref = table.column('референс', 'пример', 'эталон', 'ref')
        return [Frame(table.cell(r, num) or str(i + 1), table.cell(r, shot), table.cell(r, action),
                      table.cell(r, words), table.cell(r, dur), table.cell(r, ref))
                for i, r in enumerate(table.rows)]
    frames = []
    for line in str(text or '').splitlines():
        m = re.match(r'^\s*(?:#+\s*|[-*]\s*)?(?:кадр|сцена)\s*(\d+)\s*[:.—-]\s*(.+)$', line, re.I)
        if m:
            frames.append(Frame(m[1], '', _clean(m[2]), '', '', ''))
    return frames


@dataclass
class Series:
    title: str
    labels: list
    values: list


def _number(value: str):
    s = str(value or '').replace('\u00a0', '').replace(' ', '').replace('%', '').replace(',', '.')
    m = re.fullmatch(r'[-+]?\d+(?:\.\d+)?', s)
    return float(s) if m else None


def chart_series(text: str) -> list[Series]:
    """Numeric columns of tables (for the charts of analytics and KPI)."""
    result = []
    for table in tables(text):
        for col in range(1, len(table.header)):
            numbers = [_number(r[col]) for r in table.rows]
            if table.rows and all(n is not None for n in numbers) and len(numbers) >= 2:
                result.append(Series(f'{table.header[col]} по столбцу «{table.header[0]}»',
                                     [r[0] for r in table.rows], numbers))
    return result


def kpi_table(text: str) -> Table | None:
    return find_table(text, 'kpi', 'метрик', 'показател', 'цел')


def stages_table(text: str) -> Table | None:
    return find_table(text, 'этап', 'stage', 'шаг', 'фаз')


def calendar_weeks(posts: list[Post]) -> list[list[date]]:
    """Whole weeks (Mon–Sun) covering every dated post."""
    days = sorted(p.day for p in posts if p.day)
    if not days:
        return []
    start = days[0] - timedelta(days=days[0].weekday())
    end = days[-1] + timedelta(days=6 - days[-1].weekday())
    weeks, cur = [], start
    while cur <= end:
        weeks.append([cur + timedelta(days=i) for i in range(7)])
        cur += timedelta(days=7)
    return weeks
