"""1.1-rc2: the self-test shows whether DeepInfra is configured and answers."""
import os
import unittest
from unittest import mock

import owner_self_test


class DeepInfraPreflightTests(unittest.TestCase):
    def test_without_key_reports_gpt_reviewer_and_no_call(self):
        env = {k: v for k, v in os.environ.items() if k != 'DEEPINFRA_API_KEY'}
        env['KIE_AI_API_KEY'] = 'k'
        call = mock.Mock()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch('cloud_credentials._keyring_get', return_value=''):
            info = owner_self_test.deepinfra_preflight(call=call)
        self.assertFalse(info['deepinfra_key'])
        self.assertEqual(info['deepinfra_source'], 'нет')
        self.assertEqual(info['second_reviewer'], 'kie/gpt-6-2-sol')
        call.assert_not_called()

    def test_with_key_reports_source_reviewer_and_live_answer(self):
        call = mock.Mock(return_value={'message': {'content': 'да'}})
        with mock.patch.dict(os.environ, {'DEEPINFRA_API_KEY': 'secret-value', 'KIE_AI_API_KEY': 'k'}):
            info = owner_self_test.deepinfra_preflight(call=call)
        self.assertTrue(info['deepinfra_key'])
        self.assertEqual(info['deepinfra_source'], 'переменная среды')
        self.assertEqual(info['second_reviewer'], 'deepinfra/deepseek-ai/DeepSeek-V4.1-Flash')
        self.assertTrue(info['deepinfra_check'].startswith('отвечает'))
        self.assertNotIn('secret-value', repr(info))
        self.assertEqual(call.call_args[0][0], 'deepinfra/deepseek-ai/DeepSeek-V4.1-Flash')

    def test_failed_call_is_reported_not_raised(self):
        call = mock.Mock(side_effect=OSError('HTTP 401'))
        with mock.patch.dict(os.environ, {'DEEPINFRA_API_KEY': 'x'}):
            info = owner_self_test.deepinfra_preflight(call=call)
        self.assertTrue(info['deepinfra_check'].startswith('ошибка: OSError'))


if __name__ == '__main__':
    unittest.main()
