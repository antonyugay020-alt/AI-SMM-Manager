"""Local drafts without an independent reviewer (owner decision, rc8).

On an 8 GB PC the offline mode often has only one qualified local model, so the
two-family review rule cannot run. Instead of losing the draft, it is saved
with a remarks bar that says plainly it was NOT checked by an independent
editor. Nothing is marked as checked; the owner can revise it later via Claude.
"""

UNREVIEWED_REMARK = ('Не проверено независимым редактором: в локальном режиме нет второй '
                     'модели-рецензента. Проверьте текст сами или нажмите «Доработать» на '
                     'жёлтой плашке, когда будет доступен Claude.')


def is_local_author(model):
    """True for a model that runs on this PC (not an API provider or Ollama cloud tag)."""
    from text_providers import is_ollama_cloud_tag, parse_cloud_model
    name = str(model or '').strip()
    if not name or is_ollama_cloud_tag(name):
        return False
    try:
        return parse_cloud_model(name) is None
    except ValueError:
        return False


def reviewer_unavailable(exc):
    """The failure means 'no independent reviewer', not a broken request."""
    if getattr(exc, 'review_unavailable', False):
        return True
    text = str(exc)
    return ('модель-рецензент' in text or 'модель-редактор' in text
            or 'независимых моделей-рецензентов' in text)


def unreviewed_result(initial, reason=''):
    """Turn an author draft into a result the save-with-remarks path accepts."""
    if not isinstance(initial, dict) or initial.get('action') != 'write':
        return initial
    review = {'status': 'BLOCKED', 'pass': False, 'review_state': 'unreviewed_local',
              'reason': UNREVIEWED_REMARK,
              'issues': [{'document': 'review', 'type': 'unreviewed_local',
                          'reason': UNREVIEWED_REMARK}],
              'reviewer_unavailable_reason': str(reason)[:300]}
    return {**initial, 'action': 'write_blocked', 'quality_review': review,
            'unreviewed_local': True}
