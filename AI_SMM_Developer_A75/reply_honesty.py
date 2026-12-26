"""A plain answer must not claim that something was done (version 1.1.1).

The dialogue model's «respond» changes nothing in the project. Owner runs of
1.1 and 1.1.1-rc1 got «Задача добавлена» / «Добавляю в «Задачи»» while nothing
was saved. The answer is kept, and the owner is told that nothing changed.
"""
from __future__ import annotations

import re

_STEMS = ('добав', 'сохран', 'удал', 'созда', 'запланир', 'опубликов', 'отправ', 'переименов',
          'запис', 'внес', 'внёс', 'обнов', 'измен', 'перенес', 'перенёс', 'отмен', 'очист')
# First person past or present («добавил», «добавляю», «сохранила») and short passive
# participles («добавлена», «сохранено», «удалены»).
_CLAIM = re.compile(
    r'\b(?:' + '|'.join(_STEMS) + r')\w*?(?:ил|ила|или|ял|яла|ял[иа]?|ю|яю|аю|уе?ю|ен[аоы]?|ён|ан[аоы]?|ят[аоы]?)\b',
    re.I)
_QUESTION_OR_OFFER = re.compile(r'\?\s*$|\b(могу|можно|хотите|если нужно|если хотите|предлагаю)\b', re.I)

NOTE = ('ℹ Это ответ ассистента: в проекте ничего не изменено. Чтобы выполнить действие, '
        'попросите прямо, например «добавь задачу …», «создай документ …», «переименуй …».')


def claims_action(reply) -> bool:
    for sentence in re.split(r'(?<=[.!?])\s+', str(reply or '')):
        if _CLAIM.search(sentence) and not _QUESTION_OR_OFFER.search(sentence):
            return True
    return False


def honest_reply(reply, operation) -> str:
    text = str(reply or '')
    if operation != 'respond' or not claims_action(text):
        return text
    return text.rstrip() + '\n\n' + NOTE
