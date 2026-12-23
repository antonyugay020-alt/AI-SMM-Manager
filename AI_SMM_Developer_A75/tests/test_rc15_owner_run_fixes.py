"""rc15: fixes from the owner rc14 self-test (23.12.2026)."""
import unittest
from types import SimpleNamespace
from unittest import mock

import dialogue_runtime
import generic_text_review as g
import review_remarks
from ollama_resilience import OllamaStageError

ISSUES = [{'evidence_id': 'E1', 'reason': 'Нужна правка кадра', 'severity': 'major'}]


def _review(request, text, context, **kw):
    return {'pass': False, 'status': 'FAIL', 'issues': list(ISSUES),
            'completed_dimensions': ['requirements', 'completeness'],
            'reviewer_models': {'requirements': 'anthropic/claude-haiku-5-5'}}


class BudgetEndsInSecondRound(unittest.TestCase):
    """The shooting-tasks document: the author's time ran out in the second
    revision round. The first revision was already reviewed, so it is saved
    with its remarks (Q11) instead of being dropped as unreviewed."""

    def _run(self, fail_on):
        calls = {'n': 0}

        def repair(request, text, issues, context, **kw):
            calls['n'] += 1
            if calls['n'] == fail_on:
                raise OllamaStageError('адресная доработка текста',
                                       'author budget ended to preserve independent-review time')
            return text + ' [исправлено]'

        roles = SimpleNamespace(revision_author='anthropic/claude-sonnet-5-5', reviewer_pool=(), reason='test')
        with mock.patch.object(g, 'review_text', _review), mock.patch.object(g, 'repair_text', repair), \
                mock.patch.object(g, '_validate_text_applicability', lambda req, t, c, v, *a, **k: v), \
                mock.patch.object(g, '_reviewer_pool_is_prevalidated', lambda: True), \
                mock.patch.object(g, 'allocate_revision_roles', lambda *a, **k: roles), \
                mock.patch.object(g, 'final_repair_limit', lambda context, default: 2):
            return g.run_quality_cycle('Составь задачи на съёмки',
                                       {'action': 'write', 'answer': 'Задачи на съёмки. ' * 10}, {},
                                       reviewer=_review, repairer=repair,
                                       model='anthropic/claude-sonnet-5-5'), calls

    def test_reviewed_first_revision_keeps_its_review(self):
        out, calls = self._run(fail_on=2)
        self.assertEqual(calls['n'], 2)
        self.assertEqual(out['action'], 'write_blocked')
        self.assertTrue(out['answer'].endswith('[исправлено]'))
        review = out['quality_review']
        self.assertEqual(review['completed_dimensions'], ['requirements', 'completeness'])
        self.assertTrue(review_remarks.can_save_with_remarks(out['answer'], review))

    def test_unreviewed_revision_is_still_not_certified(self):
        # The first repair failed before any review of new text: the old draft stays.
        out, calls = self._run(fail_on=1)
        self.assertFalse(out['answer'].endswith('[исправлено]'))
        self.assertTrue(review_remarks.can_save_with_remarks(out['answer'], out['quality_review']))


class ResumeIsOnlyOnExplicitRequest(unittest.TestCase):
    def test_resume_description_excludes_adding_tasks(self):
        source = open(dialogue_runtime.__file__, encoding='utf-8').read()
        self.assertIn('просьба добавить пункт в «Задачи»', source)


if __name__ == '__main__':
    unittest.main()
