"""1.1: DeepInfra as a text provider, second reviewer and parallel review."""
import json
import threading
import time
import unittest
from unittest import mock

import assistant_cloud
import claim_support
import text_providers
from model_roles import model_family
from provider_errors import ProviderHTTPError


class DeepInfraProviderTests(unittest.TestCase):
    def test_only_checked_models_are_accepted(self):
        self.assertEqual(text_providers.parse_cloud_model('deepinfra/deepseek-ai/DeepSeek-V4.1-Flash'),
                         ('deepinfra', 'deepseek-ai/DeepSeek-V4.1-Flash'))
        with self.assertRaises(ValueError):
            text_providers.parse_cloud_model('deepinfra/some/unchecked-model')

    def test_family_differs_from_claude_and_gpt(self):
        families = {model_family(m) for m in ('deepinfra/deepseek-ai/DeepSeek-V4.1-Flash',
                                              'anthropic/claude-haiku-5-5', 'kie/gpt-6-2-sol')}
        self.assertEqual(len(families), 3)

    def test_request_uses_openai_compatible_endpoint(self):
        seen = {}

        class Response:
            def __init__(self, req):
                seen['url'] = req.full_url
                seen['body'] = json.loads(req.data)
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self):
                return json.dumps({'choices': [{'message': {'content': '{"ok": true}'}}],
                                   'usage': {'prompt_tokens': 10, 'completion_tokens': 3}}).encode()

        with mock.patch('urllib.request.urlopen', side_effect=lambda req, timeout: Response(req)):
            text, usage = text_providers._chat_request(
                'deepinfra', 'deepseek-ai/DeepSeek-V4.1-Flash', [{'role': 'user', 'content': 'x'}],
                30, 'key', 0, response_format='json_object')
        self.assertEqual(seen['url'], 'https://api.deepinfra.com/v1/openai/chat/completions')
        self.assertEqual(seen['body']['response_format'], {'type': 'json_object'})
        self.assertEqual(text, '{"ok": true}')

    def test_outage_falls_back_to_gpt_on_kie(self):
        calls = []

        def fake(model, messages, **kw):
            calls.append(model)
            if model.startswith('deepinfra/'):
                raise ProviderHTTPError('deepinfra', 402, 'Payment Required')
            return {'message': {'content': 'ok'}}

        env = {'DEEPINFRA_API_KEY': 'd', 'KIE_AI_API_KEY': 'k'}
        with mock.patch.object(text_providers, '_call_text', side_effect=fake):
            result = text_providers.call_text('deepinfra/deepseek-ai/DeepSeek-V4.1-Flash',
                                              [{'role': 'user', 'content': 'x'}], environ=env)
        self.assertEqual(calls, ['deepinfra/deepseek-ai/DeepSeek-V4.1-Flash', 'kie/gpt-6-2-sol'])
        self.assertEqual(result['message']['content'], 'ok')

    def test_outage_without_kie_key_is_reported(self):
        def fake(model, messages, **kw):
            raise ProviderHTTPError('deepinfra', 503, 'down')
        with mock.patch.object(text_providers, '_call_text', side_effect=fake):
            with self.assertRaises(ProviderHTTPError):
                text_providers.call_text('deepinfra/deepseek-ai/DeepSeek-V4.1-Flash',
                                         [{'role': 'user', 'content': 'x'}],
                                         environ={'DEEPINFRA_API_KEY': 'd'})


class ReviewPoolTests(unittest.TestCase):
    def test_deepinfra_key_selects_deepseek_second_reviewer(self):
        env = {'DEEPINFRA_API_KEY': 'd', 'KIE_AI_API_KEY': 'k'}
        self.assertEqual(assistant_cloud.review_pool(env),
                         ('anthropic/claude-haiku-5-5', 'deepinfra/deepseek-ai/DeepSeek-V4.1-Flash'))
        self.assertEqual(assistant_cloud.light_model('kie', env), assistant_cloud.DEEPINFRA_MODEL)

    def test_without_deepinfra_key_pool_is_unchanged(self):
        env = {'KIE_AI_API_KEY': 'k'}
        self.assertEqual(assistant_cloud.review_pool(env), assistant_cloud.KIE_REVIEW_POOL)
        self.assertEqual(assistant_cloud.light_model('kie', env), 'kie/gpt-6-2-sol')


class ParallelismTests(unittest.TestCase):
    def test_cloud_models_run_in_parallel_local_models_do_not(self):
        self.assertEqual(claim_support.review_parallelism('deepinfra/deepseek-ai/DeepSeek-V4.1-Flash', 9), 4)
        self.assertEqual(claim_support.review_parallelism('anthropic/claude-haiku-5-5', 3), 3)
        self.assertEqual(claim_support.review_parallelism('qwen3:8b', 9), 1)
        self.assertEqual(claim_support.review_parallelism('anthropic/claude-haiku-5-5', 1), 1)
        with mock.patch.dict('os.environ', {'AI_SMM_REVIEW_PARALLELISM': '1'}):
            self.assertEqual(claim_support.review_parallelism('anthropic/claude-haiku-5-5', 9), 1)

    def test_batches_overlap_and_results_keep_order(self):
        findings = [{'quote': f'Мы доставляем заказ за {i} часа.', 'reason': 'факт',
                     'document': 'calendar', 'evidence_segment': f'Мы доставляем заказ за {i} часа.'}
                    for i in range(1, 25)]
        active = {'now': 0, 'peak': 0}
        lock = threading.Lock()

        def ask(model, system, user, **kw):
            with lock:
                active['now'] += 1
                active['peak'] = max(active['peak'], active['now'])
            time.sleep(0.15)
            with lock:
                active['now'] -= 1
            ids = [row['finding_id'] for row in json.loads(user)['findings']]
            return json.dumps({'decisions': {i: {'statement_class': 'business_fact', 'verdict': 'unsupported',
                'source_quote_id': 'none', 'reason': 'нет источника', 'invitation_kind': 'none',
                'speech_act': 'assertion', 'assertion_subject': 'company', 'source_relation': 'none'}
                for i in ids}}, ensure_ascii=False)

        parallel = claim_support.adjudicate_factual_findings(
            'Аптека.', findings, model='anthropic/claude-haiku-5-5', ask=ask)
        self.assertGreater(active['peak'], 1)
        with mock.patch.dict('os.environ', {'AI_SMM_REVIEW_PARALLELISM': '1'}):
            active['peak'] = 0
            serial = claim_support.adjudicate_factual_findings(
                'Аптека.', findings, model='anthropic/claude-haiku-5-5', ask=ask)
        self.assertEqual(active['peak'], 1)
        self.assertEqual([x['quote'] for x in parallel['blocking']],
                         [x['quote'] for x in serial['blocking']])
        self.assertEqual(len(parallel['blocking']) + len(parallel['non_business']) + len(parallel['supported']),
                         len(findings))


if __name__ == '__main__':
    unittest.main()
