"""Stage 3b: Claude Sonnet writes, Claude reviewers check (Q10, Q11)."""
import json
import unittest
from unittest import mock

import assistant_cloud as ac
from generic_text_review import (_ACCEPTANCE_MODEL_POOL, select_reviewer_models,
                                 validate_model_assignments)
from model_roles import allocate_revision_roles

CLOUD = {'cloud': True, 'author': ac.AUTHOR_MODEL, 'review_pool': ac.REVIEW_POOL}



def setUpModule():
    # 26.12.2026: direct Anthropic/OpenAI are a reserve the owner allows per session.
    # These tests exercise those transports, so the reserve is allowed here.
    import direct_fallback
    direct_fallback.allow(True)


def tearDownModule():
    import direct_fallback
    direct_fallback.allow(False)

class AuthorScopeTests(unittest.TestCase):
    def test_local_turn_keeps_default_author_and_pool(self):
        with ac.text_author_scope({'cloud': False}, default_model='qwen3:8b') as author:
            self.assertEqual(author, 'qwen3:8b')
            self.assertIsNone(_ACCEPTANCE_MODEL_POOL.get())
        with ac.text_author_scope(None, default_model='qwen3:8b') as author:
            self.assertEqual(author, 'qwen3:8b')

    def test_cloud_turn_uses_sonnet_and_only_claude_reviewers(self):
        events = []
        with ac.text_author_scope(CLOUD, default_model='qwen3:8b', progress=events.append) as author:
            self.assertEqual(author, 'anthropic/claude-sonnet-5-5')
            self.assertEqual(_ACCEPTANCE_MODEL_POOL.get(), ac.REVIEW_POOL)
        self.assertIsNone(_ACCEPTANCE_MODEL_POOL.get())
        self.assertEqual(events[0]['stage'], 'cloud_author_selected')

    def test_cloud_models_include_review_pool(self):
        import sqlite3, os
        db = sqlite3.connect(':memory:')
        ac.set_cloud_consent(db, 'p', True)
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'k'}):
            self.assertEqual(ac.assistant_models(db, 'p')['review_pool'], ac.REVIEW_POOL)


class ReviewPanelTests(unittest.TestCase):
    def test_claude_pool_forms_valid_independent_panel(self):
        for seed in range(20):
            import random
            assignment = select_reviewer_models(ac.AUTHOR_MODEL, candidates=list(ac.REVIEW_POOL),
                                                chooser=random.Random(seed))
            self.assertEqual(set(assignment.values()), set(ac.REVIEW_POOL))
            validate_model_assignments(ac.AUTHOR_MODEL, assignment)
            self.assertNotIn(ac.AUTHOR_MODEL, assignment.values())

    def test_revision_stays_with_sonnet(self):
        roles = allocate_revision_roles(ac.AUTHOR_MODEL, list(ac.REVIEW_POOL))
        self.assertEqual(roles.revision_author, ac.AUTHOR_MODEL)
        self.assertEqual(set(roles.reviewer_pool), set(ac.REVIEW_POOL))


class TransportTests(unittest.TestCase):
    def test_schema_request_reaches_claude_as_json_object_with_schema(self):
        from ollama_resilience import request_chat
        seen = {}

        def fake(model, messages, **kw):
            seen.update(model=model, messages=messages, kw=kw)
            return {'message': {'content': json.dumps({'ok': True})}, 'done_reason': 'stop'}
        schema = {'type': 'object', 'additionalProperties': False, 'required': ['ok'],
                  'properties': {'ok': {'type': 'boolean'}}}
        with mock.patch('text_providers.call_text', side_effect=fake):
            out = request_chat({'model': 'anthropic/claude-haiku-5-5', 'stream': False, 'format': schema,
                                'messages': [{'role': 'user', 'content': 'Проверь'}]},
                               stage='review', attempts=1)
        self.assertEqual(seen['kw']['response_format'], 'json_object')
        self.assertIn('JSON Schema', seen['messages'][0]['content'])
        self.assertEqual(json.loads(out['message']['content']), {'ok': True})


if __name__ == '__main__':
    unittest.main()
