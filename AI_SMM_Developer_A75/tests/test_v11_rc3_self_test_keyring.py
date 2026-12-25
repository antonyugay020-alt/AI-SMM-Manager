"""1.1-rc3: the self-test reads keys saved in the program (Windows Credential Manager)."""
import os
import unittest
from unittest import mock

import cloud_credentials as cc
import owner_self_test


class _Vault:
    def __init__(self):
        self.store = {}
    def get_password(self, service, user):
        return self.store.get((service, user))
    def set_password(self, service, user, value):
        self.store[(service, user)] = value
    def delete_password(self, service, user):
        self.store.pop((service, user), None)


class SelfTestKeyStoreTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(cc.enable_keyring_store, False)
        self.addCleanup(cc._SESSION_KEYS.clear)

    def test_saved_key_is_seen_by_the_self_test(self):
        vault = _Vault()
        vault.store[(cc.KEYRING_SERVICE, 'deepinfra')] = 'saved-in-program'
        env = {k: v for k, v in os.environ.items() if k not in ('DEEPINFRA_API_KEY', 'AI_SMM_DISABLE_KEYRING')}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch('keyring.get_keyring', return_value=vault), \
                mock.patch('keyring.get_password', side_effect=vault.get_password):
            cc.enable_keyring_store(False)
            self.assertEqual(cc.get_api_key('deepinfra'), '')      # the rc1/rc2 situation
            self.assertTrue(owner_self_test.open_key_store())
            self.assertEqual(cc.get_api_key('deepinfra'), 'saved-in-program')
            info = owner_self_test.deepinfra_preflight(call=lambda *a, **k: {'message': {'content': 'да'}})
        self.assertTrue(info['deepinfra_key'])
        self.assertEqual(info['deepinfra_source'], 'диспетчер учётных данных Windows')

    def test_main_opens_the_store_before_anything_else(self):
        order = []
        with mock.patch.object(owner_self_test, 'open_key_store', side_effect=lambda: order.append('store')), \
                mock.patch.object(owner_self_test, 'orchestrate', side_effect=lambda a: order.append('run') or 0):
            owner_self_test.main([])
        self.assertEqual(order, ['store', 'run'])

    def test_remembered_key_shows_as_stored(self):
        vault = _Vault()
        with mock.patch.dict(os.environ, {'AI_SMM_DISABLE_KEYRING': ''}), \
                mock.patch('keyring.get_keyring', return_value=vault), \
                mock.patch('keyring.get_password', side_effect=vault.get_password), \
                mock.patch('keyring.set_password', side_effect=vault.set_password):
            cc.enable_keyring_store(True)
            cc.set_api_key('deepinfra', 'abc-123', remember=True)
            self.assertEqual(cc.key_source('deepinfra'), 'keyring')
            cc.set_api_key('deepinfra', 'session-only', remember=False)
            self.assertEqual(cc.key_source('deepinfra'), 'session')


if __name__ == '__main__':
    unittest.main()
