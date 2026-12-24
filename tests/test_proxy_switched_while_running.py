"""A proxy program is started, ended or changed while DeepSteam runs (ADR 0100).

The Windows setting is a stand-in; the real one is neither read nor changed.
"""
from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib import request as urlrequest

import httpx

from integration import model_connection
from scripts import storage_paths

ROOT = Path(__file__).resolve().parents[1]
CLASH = {'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'}
OPENAI, HOME = 'https://api.openai.com/v1', 'http://192.168.1.20:11434/v1'


class ProxySwitchedWhileRunning(unittest.TestCase):
    def setUp(self):
        self.setting, self.exceptions = {}, ''
        self.enterContext(patch.dict(os.environ, {}))
        for name in list(os.environ):
            if name.lower().endswith('_proxy') or name == storage_paths.PROXY_COPIED:
                del os.environ[name]
        self.enterContext(patch.object(urlrequest, 'getproxies_registry', lambda: dict(self.setting), create=True))
        self.enterContext(patch.object(urlrequest, 'proxy_bypass_registry', create=True,
            new=lambda host: urlrequest._proxy_bypass_winreg_override(host, self.exceptions)))
        self.storage = storage_paths.StoragePaths(ROOT, ROOT)

    def start(self):
        """DeepSteam starts one program from another; each gets the environment of the one before."""
        for _ in range(3):
            os.environ.update(self.storage.child_environment())

    def test_a_proxy_that_was_started_later_is_used(self):
        self.start()
        self.assertIsNone(model_connection._proxy(OPENAI))
        self.setting = CLASH
        self.assertEqual(model_connection._proxy(OPENAI), 'http://127.0.0.1:7890')
        self.assertEqual(model_connection._network(OPENAI)['computer'], CLASH)
        storage_paths.take_over_proxies()
        self.assertEqual(urlrequest.getproxies()['https'], 'http://127.0.0.1:7890')

    def test_a_proxy_that_has_ended_is_used_no_longer(self):
        self.setting = CLASH
        self.start()
        self.assertEqual(urlrequest.getproxies()['https'], 'http://127.0.0.1:7890')
        self.setting = {}
        self.assertIsNone(model_connection._proxy(OPENAI))
        self.assertEqual(model_connection._network(OPENAI)['computer'], {})
        self.assertEqual(self.storage.child_environment()['HTTPS_PROXY'], '', 'a program that starts now')
        storage_paths.take_over_proxies()
        self.assertNotIn('https', urlrequest.getproxies())

    def test_this_computer_and_the_exceptions_of_windows_are_reached_directly(self):
        self.setting, self.exceptions = CLASH, 'localhost;127.*;192.168.*;*.school.test;<local>'
        self.start()
        for address in ('http://127.0.0.1:11434/v1', 'http://localhost:1234/v1', 'http://[::1]:8080/v1', HOME,
                        'https://models.school.test/v1', 'http://workstation:8000/v1'):
            self.assertIsNone(model_connection._proxy(address), address)
        self.assertEqual(model_connection._proxy(OPENAI), 'http://127.0.0.1:7890')

    def test_a_socks_proxy_serves_the_host_and_stays_out_of_the_environment(self):
        self.setting = {'socks': 'socks://127.0.0.1:1080', 'http': 'socks4://127.0.0.1:1080', 'https': 'socks4://127.0.0.1:1080'}
        self.start()
        self.assertEqual(model_connection._proxy(OPENAI), 'socks4://127.0.0.1:1080')
        self.assertEqual({key for key in urlrequest.getproxies() if key != 'no'}, set(), 'the bundled httpx cannot open one')

    def test_a_setting_without_an_address_is_none(self):
        self.setting = {'http': 'http://', 'https': 'http://'}
        self.start()
        self.assertIsNone(model_connection._proxy(OPENAI))
        self.assertNotIn('https', urlrequest.getproxies())

    def test_the_environment_of_the_learner_stays_the_last_word(self):
        os.environ['HTTPS_PROXY'] = 'http://own.test:8080'
        self.start()
        self.setting = CLASH
        self.assertEqual(model_connection._proxy(OPENAI), 'http://own.test:8080')
        self.assertNotIn('computer', model_connection._network(OPENAI))
        storage_paths.take_over_proxies()
        self.assertEqual(os.environ['HTTPS_PROXY'], 'http://own.test:8080')

    def test_a_socks_proxy_of_the_learners_environment_does_not_stop_the_other_clients(self):
        os.environ.update({'ALL_PROXY': 'socks5://127.0.0.1:7891', 'HTTP_PROXY': 'http://127.0.0.1:7890'})
        self.start()
        storage_paths.set_socks_aside()
        httpx.AsyncClient()
        self.assertEqual(model_connection._proxy(OPENAI), 'socks5://127.0.0.1:7891')
        self.assertEqual(model_connection._proxy('http://models.test/v1'), 'http://127.0.0.1:7890')
        self.assertIsNone(model_connection._proxy('http://127.0.0.1:11434/v1'))


class SignInWithAChatGPTAccount(unittest.IsolatedAsyncioTestCase):
    async def test_the_sign_in_is_renewed_through_the_present_proxy(self):
        from deeptutor.services.codex_auth import service
        asked = []

        class Way(httpx.AsyncBaseTransport):
            def __init__(self, proxy=None, **_more):
                self.proxy = proxy

            async def handle_async_request(self, request):
                asked.append(self.proxy)
                return httpx.Response(200, json={})

        with (patch.dict(os.environ, {storage_paths.PROXY_COPIED: '1'}),
              patch.object(urlrequest, 'getproxies_registry', lambda: dict(self.setting), create=True),
              patch.object(urlrequest, 'proxy_bypass_registry', lambda host: False, create=True),
              patch.object(httpx, 'AsyncHTTPTransport', Way),
              # Without the Host the service goes out itself, by the same choice.
              patch('integration.host_transport._host_token', side_effect=OSError)):
            self.setting = {}
            async with service._account_client() as client:
                for self.setting in ({}, CLASH, {}):
                    await client.post('https://auth.openai.test/oauth/token', data={'grant_type': 'refresh_token'})
        self.assertEqual(asked, [None, 'http://127.0.0.1:7890', None])


class SafetyCheckOfSearchResults(unittest.TestCase):
    def test_the_check_goes_out_through_the_present_proxy(self):
        from deeptutor.services.search import source_filter

        for proxy in ("http://127.0.0.1:7890", "http://127.0.0.1:7897"):
            with patch.dict(os.environ, {"HTTPS_PROXY": proxy, "https_proxy": proxy}):
                ways = [h.proxies.get("https") for h in source_filter._opener().handlers if hasattr(h, "proxies")]
            self.assertEqual([proxy], ways)
