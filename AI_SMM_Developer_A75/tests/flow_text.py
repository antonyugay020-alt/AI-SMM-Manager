"""Readable text for a flowchart box (version 1.4.1).

The flowchart puts each section of a document in a box. A section body may hold a Markdown table
or list; drawn as is it showed «| Цель | KPI | Срок | |---|---|---| | Охват | …». Here a table
becomes its rows, one per line, without the header and the separator.
"""
from __future__ import annotations

import re

_SEPARATOR = re.compile(r'^\|?\s*:?-{2,}')


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip('|').split('|')]


def readable_body(body: str) -> str:
    """``body`` is the section text joined with spaces, as the flowchart builds it."""
    if '|' not in body:
        return body
    rows = []
    text = []
    for part in re.findall(r'\|[^\n]*?\|(?=\s*(?:\||$))|[^|]+', body):
        part = part.strip()
        if not part:
            continue
        if part.startswith('|'):
            rows.append(part)
        else:
            text.append(part)
    if not rows:
        return body
    lines = []
    header_done = False
    for row in rows:
        cells = _cells(row)
        if all(re.fullmatch(r':?-{2,}:?', c or '--') for c in cells):
            header_done = True
            continue
        if not header_done:
            continue          # the header row: column names, not data
        lines.append(' · '.join(c for c in cells if c))
    if not header_done:       # no separator: not a real table
        lines = [' · '.join(c for c in _cells(r) if c) for r in rows]
    return '\n'.join(([' '.join(text)] if text else []) + lines)
