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


# «правило автоматически не сохраняется», «я не могу сохранить», «не запоминаю между сессиями».
_DENIAL = re.compile(r'\bне\s+(?:\w+\s+){0,2}(?:сохран|запомина|записыва|добавля|могу\s+(?:сохран|запомн|запис|добав))\w*', re.I)


def drop_save_denials(reply) -> str:
    """Remove sentences that deny a save the program has just made (owner 1.1.1-rc2 run:
    the rule was saved by the card, the answer said it «автоматически не сохраняется»)."""
    parts = re.split(r'(?<=[.!?])\s+', str(reply or '').strip())
    kept = [p for p in parts if not _DENIAL.search(p)]
    return ' '.join(kept).strip() or str(reply or '')


def honest_reply(reply, operation, *, saved=False) -> str:
    """``saved``: the task card saved tasks or rules in this turn, so a claim is true
    and a denial is false."""
    text = str(reply or '')
    if operation != 'respond':
        return text
    if saved:
        return drop_save_denials(text)
    if not claims_action(text):
        return text
    return text.rstrip() + '\n\n' + NOTE
