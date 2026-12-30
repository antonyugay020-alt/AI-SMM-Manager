"""How the program's own messages look in the chat (version 1.4.1).

``append_chat`` speakers other than the owner and the assistant («Система», «Пакетная обработка»,
«Ошибка …») are the program speaking: hints for a button that cannot act yet, progress of a task
chain, errors. They are not part of the saved conversation, so they are drawn as one small line,
not as a message bubble.
"""
from __future__ import annotations

import html

SYSTEM = 'Система'


def notice_html(speaker: str, message: str, color: str) -> str:
    who = '' if speaker == SYSTEM else '<b>' + html.escape(speaker) + ':</b> '
    text = html.escape(str(message)).replace('\n', '<br>')
    return (f'<p style="margin:2px 10px 8px 10px;font-size:12px;color:{color};">'
            f'ℹ {who}{text}</p><p></p>')
