"""Stage 2: keys, Claude provider, Kie client, usage ledger, hardware profiles."""
import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cloud_credentials as cc
import hardware_profile as hp
import kie_client
import text_providers as tp
import usage_ledger as ul
from provider_errors import ProviderHTTPError



def setUpModule():
    # 26.12.2026: direct Anthropic/OpenAI are a reserve the owner allows per session.
    # These tests exercise those transports, so the reserve is allowed here.
    import direct_fallback
    direct_fallback.allow(True)


def tearDownModule():
    import direct_fallback
    direct_fallback.allow(False)

class CredentialStoreTests(unittest.TestCase):
    def setUp(self):
        for p in ('anthropic', 'kie', 'openai'):
            cc.clear_api_key(p)
        cc.enable_keyring_store(False)

    tearDown = setUp

    def test_keyring_is_off_unless_application_enables_it(self):
        self.assertFalse(cc.keyring_available())
        with self.assertRaises(RuntimeError):
            cc.set_api_key('anthropic', 'sk-ant-test', remember=True)
        # The session key is still set even though persisting failed.
        self.assertEqual(cc.get_api_key('anthropic'), 'sk-ant-test')

    def test_precedence_session_then_environment_then_keyring(self):
        cc._KEYRING_ENABLED = True
        fake = {'anthropic': 'from-vault'}
        with mock.patch.object(cc, 'keyring_available', return_value=True), \
             mock.patch.object(cc, '_keyring_get', side_effect=lambda p: fake.get(p, '')), \
             mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': ''}):
            self.assertEqual(cc.get_api_key('anthropic'), 'from-vault')
            self.assertEqual(cc.key_source('anthropic'), 'keyring')
            with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'from-env'}):
                self.assertEqual(cc.get_api_key('anthropic'), 'from-env')
                cc.set_api_key('anthropic', 'from-session')
                self.assertEqual(cc.get_api_key('anthropic'), 'from-session')
                self.assertEqual(cc.key_source('anthropic'), 'session')

    def test_explicit_environ_is_isolated(self):
        cc.set_api_key('kie', 'session-kie')
        self.assertEqual(cc.get_api_key('kie', environ={}), '')
        self.assertEqual(cc.get_api_key('kie', environ={'KIE_AI_API_KEY': 'x'}), 'x')

    def test_openai_generic_api_shares_legacy_session_key(self):
        cc.set_api_key('openai', 'sk-legacy')
        self.assertEqual(cc.get_openai_key(), 'sk-legacy')
        cc.clear_api_key('openai')
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': ''}):
            self.assertEqual(cc.get_openai_key(), '')

    def test_validation_and_masking(self):
        for bad in ('', '  ', 'a\nb'):
            with self.assertRaises(ValueError):
                cc.set_api_key('anthropic', bad)
        with self.assertRaises(ValueError):
            cc.set_api_key('unknown', 'k')
        self.assertEqual(cc.mask_key('sk-ant-1234567890'), 'sk-a…7890')
        self.assertNotIn('5678', cc.mask_key('sk-ant-1234567890'))

    def test_environment_disable_switch(self):
        with mock.patch.dict(os.environ, {'AI_SMM_DISABLE_KEYRING': '1'}):
            self.assertFalse(cc.enable_keyring_store())

    def test_remember_writes_vault_and_forget_deletes(self):
        vault = {}
        fake = SimpleNamespace(set_password=lambda s, u, v: vault.__setitem__((s, u), v),
                               delete_password=lambda s, u: vault.pop((s, u)))
        with mock.patch.object(cc, 'keyring_available', return_value=True), \
             mock.patch.dict('sys.modules', {'keyring': fake}):
            self.assertTrue(cc.set_api_key('kie', 'kie-key', remember=True))
            self.assertEqual(vault[(cc.KEYRING_SERVICE, 'kie')], 'kie-key')
            cc.clear_api_key('kie', forget=True)
            self.assertEqual(vault, {})


def _response(text='Готово', stop='end_turn', model='claude-sonnet-5-5', category=None):
    return SimpleNamespace(
        stop_reason=stop, model=model,
        stop_details=SimpleNamespace(category=category) if category else None,
        content=[SimpleNamespace(type='thinking', thinking=''),
                 SimpleNamespace(type='text', text=text)],
        usage=SimpleNamespace(input_tokens=1000, output_tokens=500,
                              cache_read_input_tokens=0, cache_creation_input_tokens=None))


class FakeClient:
    def __init__(self, response=None, error=None):
        self.calls = []
        self.response, self.error = response or _response(), error
        create = self._create
        self.messages = SimpleNamespace(create=lambda **kw: create('messages', kw))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: create('beta', kw)))

    def _create(self, kind, kwargs):
        self.calls.append((kind, kwargs))
        if self.error:
            raise self.error
        return self.response


class AnthropicProviderTests(unittest.TestCase):
    def setUp(self):
        ul.reset_memory_for_tests()

    def _call(self, client, model='anthropic/claude-sonnet-5-5', **kw):
        with mock.patch.object(tp, '_make_anthropic_client', return_value=client):
            return tp.call_text(model, [
                {'role': 'system', 'content': 'Ты SMM-редактор.'},
                {'role': 'assistant', 'content': 'Привет'},
                {'role': 'user', 'content': 'Напиши пост'},
                {'role': 'user', 'content': 'про аптеку'}],
                environ={'ANTHROPIC_API_KEY': 'sk-ant-test'}, **kw)

    def test_parse_and_defaults(self):
        self.assertEqual(tp.parse_cloud_model('anthropic/claude-haiku-5-5'),
                         ('anthropic', 'claude-haiku-5-5'))
        with self.assertRaises(ValueError):
            tp.parse_cloud_model('anthropic/gpt-5')
        self.assertEqual(tp.ANTHROPIC_AUTHOR_MODEL, 'anthropic/claude-sonnet-5-5')
        self.assertEqual(tp.ANTHROPIC_REVIEWER_MODEL, 'anthropic/claude-haiku-5-5')

    def test_sonnet_request_shape_uses_server_fallbacks_and_no_temperature(self):
        client = FakeClient()
        result = self._call(client, temperature=0.9)
        kind, kw = client.calls[0]
        self.assertEqual(kind, 'beta')
        self.assertEqual(kw['fallbacks'], 'default')
        self.assertEqual(kw['betas'], ['server-side-fallback-2026-07-01'])
        self.assertNotIn('temperature', kw)
        self.assertEqual(kw['system'], 'Ты SMM-редактор.')
        self.assertEqual(kw['messages'][0]['role'], 'user')
        self.assertEqual([m['role'] for m in kw['messages']], ['user', 'assistant', 'user'])
        self.assertIn('про аптеку', kw['messages'][-1]['content'])
        self.assertEqual(result['message']['content'], 'Готово')
        self.assertEqual(result['usage']['input_tokens'], 1000)
        self.assertEqual(ul.month_total()['by_provider']['anthropic'], 0.007)

    def test_haiku_uses_plain_messages_and_json_instruction(self):
        client = FakeClient(_response('{"ok": true}', model='claude-haiku-5-5'))
        self._call(client, model='anthropic/claude-haiku-5-5', response_format='json_object')
        kind, kw = client.calls[0]
        self.assertEqual(kind, 'messages')
        self.assertNotIn('fallbacks', kw)
        self.assertIn('JSON', kw['system'])

    def test_refusal_is_reported(self):
        client = FakeClient(_response('', stop='refusal', category='cyber'))
        with self.assertRaises(tp.ProviderRefusal) as ctx:
            self._call(client)
        self.assertEqual(ctx.exception.category, 'cyber')

    def test_status_error_maps_without_leaking_key_or_body(self):
        import anthropic, httpx
        request = httpx.Request('POST', 'https://api.anthropic.com/v1/messages')
        response = httpx.Response(429, request=request)
        error = anthropic.RateLimitError('secret body sk-ant-test', response=response,
                                         body={'error': {'type': 'rate_limit_error', 'message': 'sk-ant-test'}})
        with self.assertRaises(ProviderHTTPError) as ctx:
            self._call(FakeClient(error=error))
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(ctx.exception.provider_error_code, 'rate_limit_error')
        self.assertNotIn('sk-ant-test', str(ctx.exception))

    def test_connection_error_maps_to_urllib_error_for_existing_retry_loops(self):
        import anthropic, httpx
        error = anthropic.APIConnectionError(request=httpx.Request('POST', 'https://x'))
        with self.assertRaises(urllib.error.URLError):
            self._call(FakeClient(error=error))

    def test_missing_key_sends_nothing(self):
        client = FakeClient()
        with mock.patch.object(tp, '_make_anthropic_client', return_value=client):
            with self.assertRaises(RuntimeError):
                tp.call_text('anthropic/claude-sonnet-5-5', [{'role': 'user', 'content': 'x'}],
                             environ={})
        self.assertEqual(client.calls, [])

    def test_configured_models_require_explicit_enable(self):
        env = {'AI_SMM_CLOUD_MODELS': 'anthropic/claude-sonnet-5-5', 'ANTHROPIC_API_KEY': 'k'}
        self.assertEqual(tp.configured_cloud_models(env), [])
        env['AI_SMM_ENABLE_ANTHROPIC_API'] = '1'
        self.assertEqual(tp.configured_cloud_models(env), ['anthropic/claude-sonnet-5-5'])


class UsageLedgerTests(unittest.TestCase):
    def setUp(self):
        ul.reset_memory_for_tests()
        ul.configure_usage_ledger(None)

    tearDown = setUp

    def test_prices_and_estimates(self):
        self.assertEqual(ul.estimate_text_cost('anthropic', 'claude-sonnet-5-5', 1_000_000, 100_000), 3.0)
        self.assertEqual(ul.estimate_text_cost('anthropic', 'claude-haiku-5-5', 2_000_000, 0), 0.2)
        self.assertIsNone(ul.estimate_text_cost('groq', 'x', 1, 1))
        self.assertEqual(ul.credits_to_usd(4), 0.02)
        self.assertGreater(ul.estimate_prompt_cost('anthropic', 'claude-sonnet-5-5', 3000), 0)

    def test_file_ledger_stores_no_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            ul.configure_usage_ledger(tmp)
            ul.record_text_usage('anthropic', 'claude-sonnet-5-5',
                                 {'input_tokens': 10, 'output_tokens': 5}, purpose='пост')
            ul.record_usage('kie', 'google/nano-banana-edit', cost_usd=0.02)
            files = list(Path(tmp).glob('usage_*.jsonl'))
            self.assertEqual(len(files), 1)
            rows = [json.loads(x) for x in files[0].read_text(encoding='utf-8').splitlines()]
            self.assertEqual({r['provider'] for r in rows}, {'anthropic', 'kie'})
            self.assertEqual(set(rows[0]) - {'time', 'provider', 'model', 'purpose', 'cost_usd',
                                              'input_tokens', 'output_tokens'}, set())
            self.assertAlmostEqual(ul.month_total()['by_provider']['kie'], 0.02)


class FakeHTTP:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        return io.BytesIO(data)


class KieClientTests(unittest.TestCase):
    def setUp(self):
        ul.reset_memory_for_tests()

    def test_requires_key(self):
        with mock.patch.object(cc, 'get_api_key', return_value=''):
            with self.assertRaises(kie_client.KieError):
                kie_client.KieClient()

    def test_paid_task_needs_approved_cost(self):
        http = FakeHTTP([])
        client = kie_client.KieClient('k', urlopen=http)
        with self.assertRaises(kie_client.KieError):
            client.create_task('google/nano-banana-edit', {'prompt': 'x'}, approved_usd=None)
        self.assertEqual(http.requests, [])

    def test_run_polls_until_success_and_records_cost(self):
        result = json.dumps({'resultUrls': ['https://cdn/x.png']})
        http = FakeHTTP([{'code': 200, 'data': {'taskId': 't1'}},
                         {'code': 200, 'data': {'state': 'generating'}},
                         {'code': 200, 'data': {'state': 'success', 'resultJson': result}}])
        client = kie_client.KieClient('secret-kie', urlopen=http, sleep=lambda s: None)
        status = client.run('google/nano-banana-edit',
                            {'prompt': 'убрать фон', 'image_urls': ['https://u/1.jpg']},
                            approved_usd=kie_client.estimate_usd('google/nano-banana-edit'))
        self.assertEqual(status['result_urls'], ['https://cdn/x.png'])
        create = http.requests[0]
        self.assertTrue(create.full_url.endswith('/api/v1/jobs/createTask'))
        self.assertEqual(create.get_header('Authorization'), 'Bearer secret-kie')
        self.assertEqual(json.loads(create.data)['model'], 'google/nano-banana-edit')
        self.assertIn('taskId=t1', http.requests[1].full_url)
        self.assertAlmostEqual(ul.month_total()['by_provider']['kie'], 0.02)

    def test_failed_task_and_api_error(self):
        http = FakeHTTP([{'code': 200, 'data': {'state': 'fail', 'failCode': '501'}}])
        client = kie_client.KieClient('k', urlopen=http)
        with self.assertRaises(kie_client.KieTaskFailed):
            client.wait('t2')
        http = FakeHTTP([{'code': 402, 'msg': 'no credits'}])
        with self.assertRaises(ProviderHTTPError) as ctx:
            kie_client.KieClient('k', urlopen=http).credits()
        self.assertEqual(ctx.exception.status_code, 402)
        err = urllib.error.HTTPError('https://api.kie.ai', 401, 'no', {}, io.BytesIO(b'k'))
        with self.assertRaises(ProviderHTTPError):
            kie_client.KieClient('k', urlopen=FakeHTTP([err])).credits()

    def test_upload_and_download_never_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, 'фото.jpg')
            src.write_bytes(b'JPEG')
            http = FakeHTTP([{'code': 200, 'data': {'downloadUrl': 'https://tmp/фото.jpg'}}, b'PNG'])
            client = kie_client.KieClient('k', urlopen=http)
            self.assertEqual(client.upload(src), 'https://tmp/фото.jpg')
            self.assertIn(b'JPEG', http.requests[0].data)
            out = client.download('https://cdn/x.png', Path(tmp, 'result.png'))
            self.assertEqual(out.read_bytes(), b'PNG')
            with self.assertRaises(FileExistsError):
                client.download('https://cdn/x.png', out)
            self.assertEqual(src.read_bytes(), b'JPEG')


class HardwareProfileTests(unittest.TestCase):
    def hw(self, vram):
        return {'gpu_detected': vram is not None, 'vram_mb': vram, 'gpu': 'GPU'}

    def test_tiers_follow_vram(self):
        cases = {None: 'cpu', 8192: 'vram8', 12288: 'vram12', 16384: 'vram12', 24576: 'vram24'}
        for vram, key in cases.items():
            self.assertEqual(hp.select_profile(self.hw(vram), environ={})['key'], key)

    def test_vram_limit_emulates_8gb_card(self):
        profile = hp.select_profile(self.hw(12288), environ={'AI_SMM_VRAM_LIMIT_MB': '8192'})
        self.assertEqual(profile['key'], 'vram8')
        self.assertTrue(profile['vram_limited'])
        self.assertIn('8192', '\n'.join(hp.describe_profile(profile)))

    def test_manual_override_and_validation(self):
        self.assertEqual(hp.select_profile(self.hw(8192), override='cpu', environ={})['key'], 'cpu')
        with self.assertRaises(ValueError):
            hp.select_profile(self.hw(8192), override='huge', environ={})

    def test_8gb_profile_keeps_one_heavy_model_and_cloud_image_edit(self):
        profile = hp.select_profile(self.hw(8192), environ={})
        self.assertEqual(profile['max_heavy_models'], 1)
        self.assertFalse(profile['local_image_edit'])
        self.assertEqual(profile['local_text_model'], 'qwen3:8b')


if __name__ == '__main__':
    unittest.main()


class ApiKeysDialogTests(unittest.TestCase):
    def test_dialog_saves_and_deletes_without_showing_key(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        import api_keys_panel
        cc.enable_keyring_store(False)
        cc.clear_api_key('anthropic')
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': ''}):
            dialog = api_keys_panel.ApiKeysDialog()
            status, field, remember = dialog.rows['anthropic']
            self.assertFalse(remember.isEnabled())
            field.setText('sk-ant-0123456789')
            dialog.save_key('anthropic')
            self.assertEqual(cc.get_api_key('anthropic'), 'sk-ant-0123456789')
            self.assertNotIn('0123456789', status.text())
            self.assertEqual(field.text(), '')
            dialog.delete_key('anthropic')
            self.assertEqual(cc.get_api_key('anthropic'), '')
            dialog.deleteLater()
        self.assertIn('Расходы', api_keys_panel.usage_summary_text())
        self.assertTrue(app)
