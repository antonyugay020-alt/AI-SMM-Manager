"""Old Office formats for «Принять проект» (version 1.3, decision Q36): Word 97–2003 .doc and Excel .xls.

Qt-free. A .doc is read from its piece table (the text Word itself shows), a .xls with xlrd; both
become plain text, tables become Markdown tables like the other intake readers produce.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

TEXT_LIMIT = 200_000
MAX_ROWS = 500


class LegacyFormatError(Exception):
    pass


def _clean_word(text: str) -> str:
    # Field codes: \x13 instruction \x14 shown result \x15 — keep the result only.
    text = re.sub(r'\x13[^\x13\x14\x15]*\x14', '', text)
    text = re.sub(r'\x13[^\x13\x14\x15]*\x15', '', text)
    text = text.replace('\x15', '')
    # A table cell ends with \x07 and a row with one more \x07 (no paragraph mark between rows).
    text = text.replace('\x07\x07', '\x07\n')
    rows, in_table = [], False
    for line in text.replace('\r', '\n').split('\n'):
        if '\x07' in line:
            cells = [re.sub(r'[\x00-\x1f]', ' ', c).strip() for c in line.split('\x07')]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                rows.append('| ' + ' | '.join(cells) + ' |')
                if not in_table:
                    rows.append('|' + '---|' * len(cells))
                in_table = True
                continue
        in_table = False
        line = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', ' ', line)
        rows.append(line.rstrip())
    out = '\n'.join(rows)
    return re.sub(r'\n{3,}', '\n\n', out).strip()


def doc_text(path, limit: int = TEXT_LIMIT) -> str:
    """Text of a Word 97–2003 document."""
    import olefile
    try:
        ole = olefile.OleFileIO(str(path))
    except (OSError, ValueError) as exc:
        raise LegacyFormatError('Не документ Word 97–2003') from exc
    try:
        if not ole.exists('WordDocument'):
            raise LegacyFormatError('В файле нет текста Word')
        word = ole.openstream('WordDocument').read()
        if len(word) < 34 or struct.unpack_from('<H', word, 0)[0] != 0xA5EC:
            raise LegacyFormatError('Неизвестный формат Word')
        flags = struct.unpack_from('<H', word, 0x0A)[0]
        if flags & 0x0100:
            raise LegacyFormatError('Документ защищён паролем')
        table_name = '1Table' if flags & 0x0200 else '0Table'
        if not ole.exists(table_name):
            raise LegacyFormatError('В файле нет таблицы текста Word')
        table = ole.openstream(table_name).read()
        # FIB: base (32) | csw + rgW | cslw + rgLw | cbRgFcLcb + rgFcLcb; fcClx/lcbClx is pair 33.
        pos = 32
        csw = struct.unpack_from('<H', word, pos)[0]
        pos += 2 + 2 * csw
        cslw = struct.unpack_from('<H', word, pos)[0]
        pos += 2 + 4 * cslw + 2
        fc_clx, lcb_clx = struct.unpack_from('<II', word, pos + 33 * 8)
        clx = table[fc_clx:fc_clx + lcb_clx]
        i = 0
        while i < len(clx) and clx[i] == 0x01:          # Prc: property modifiers, skipped
            i += 3 + struct.unpack_from('<H', clx, i + 1)[0]
        if i >= len(clx) or clx[i] != 0x02:
            raise LegacyFormatError('Не найдена таблица фрагментов текста')
        lcb = struct.unpack_from('<I', clx, i + 1)[0]
        plc = clx[i + 5:i + 5 + lcb]
        count = (lcb - 4) // 12
        cps = struct.unpack_from(f'<{count + 1}I', plc, 0)
        parts, total = [], 0
        for k in range(count):
            fc = struct.unpack_from('<I', plc, 4 * (count + 1) + 8 * k + 2)[0]
            length = cps[k + 1] - cps[k]
            if fc & 0x40000000:                           # 8-bit text
                start = (fc & 0x3FFFFFFF) // 2
                chunk = word[start:start + length].decode('cp1252', 'replace')
            else:
                chunk = word[fc:fc + 2 * length].decode('utf-16-le', 'replace')
            parts.append(chunk)
            total += len(chunk)
            if total >= limit:
                break
    except struct.error as exc:
        raise LegacyFormatError('Документ Word повреждён') from exc
    finally:
        ole.close()
    return _clean_word(''.join(parts))[:limit]


def _cell(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return ' '.join(str(value).split()) if value not in (None, '') else ''


def xls_text(path, limit: int = TEXT_LIMIT) -> str:
    """Every sheet of an Excel 97–2003 workbook as a Markdown table."""
    import xlrd
    try:
        book = xlrd.open_workbook(str(path), on_demand=True)
    except Exception as exc:
        raise LegacyFormatError('Не книга Excel 97–2003') from exc
    parts = []
    try:
        for sheet in book.sheets():
            rows = []
            for r in range(min(sheet.nrows, MAX_ROWS)):
                values = [_cell(v) for v in sheet.row_values(r)]
                if any(values):
                    rows.append(values)
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [''] * (width - len(r)) for r in rows]
            lines = ['| ' + ' | '.join(rows[0]) + ' |', '|' + '---|' * width]
            lines += ['| ' + ' | '.join(r) + ' |' for r in rows[1:]]
            parts.append(f'## {sheet.name}\n\n' + '\n'.join(lines))
    finally:
        book.release_resources()
    return '\n\n'.join(parts)[:limit]


def read(path, limit: int = TEXT_LIMIT) -> str:
    ext = Path(path).suffix.lower()
    if ext == '.doc':
        return doc_text(path, limit)
    if ext == '.xls':
        return xls_text(path, limit)
    raise LegacyFormatError('Формат не поддерживается')
