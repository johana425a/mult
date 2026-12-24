"""Windows names a script that chooses the proxy (ADR 0100).

The setting is a stand-in everywhere. On Windows the script itself is fetched
and run by the real WinHTTP, from a server of this test.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
import unittest
from unittest.mock import patch
from urllib import request as urlrequest

from integration import model_connection, proxy_script
from scripts import storage_paths

SCRIPT = '''function FindProxyForURL(url, host) {
  if (dnsDomainIs(host, ".openai.com") || host == "www.google.com") return "PROXY 127.0.0.1:10809; DIRECT";
  return "DIRECT";
}'''
OPENAI, DEEPSEEK = 'https://api.openai.com/v1', 'https://api.deepseek.com/v1'


class ProxyScript(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}))
        for name in list(os.environ):
            if name.lower().endswith('_proxy'):
                del os.environ[name]
        os.environ.update({storage_paths.PROXY_COPIED: '1', 'NO_PROXY': '127.0.0.1,localhost,::1'})
        self.setting, self.asked = {}, []
        self.enterContext(patch.object(urlrequest, 'getproxies_registry', lambda: dict(self.setting), create=True))
        self.enterContext(patch.object(urlrequest, 'proxy_bypass_registry', lambda host: False, create=True))
        self.enterContext(patch.object(proxy_script, 'script_address', lambda: 'http://127.0.0.1:10810/pac'))
        self.enterContext(patch.object(proxy_script, 'KEPT_S', 10 ** 9))
        for forget in (proxy_script._asked.cache_clear, proxy_script._silent.clear):
            forget()
            self.addCleanup(forget)

    def says(self, script, url):
        self.asked.append(url)
        if 'openai' in url or 'google' in url:
            return '127.0.0.1:10809;127.0.0.1:10811'
        return ''

    def test_each_service_goes_the_way_that_the_script_names(self):
        with patch.object(proxy_script, '_windows_says', self.says):
            self.assertEqual(model_connection._proxy(OPENAI), 'http://127.0.0.1:10809')
            self.assertIsNone(model_connection._proxy(DEEPSEEK))
            self.assertIsNone(model_connection._proxy('http://127.0.0.1:11434/v1'))
            self.assertEqual(model_connection._network(DEEPSEEK)['computer'],
                             {'http': 'http://127.0.0.1:10809', 'https': 'http://127.0.0.1:10809'})
            model_connection._proxy(OPENAI + '/chat/completions')
        self.assertEqual(self.asked, ['https://api.openai.com/', 'https://api.deepseek.com/', 'https://www.google.com/'],
                         'Windows is asked once, and never for this computer')

    def test_a_proxy_that_is_named_itself_comes_first(self):
        self.setting = {'https': 'http://127.0.0.1:7890'}
        with patch.object(proxy_script, '_windows_says', self.says):
            self.assertEqual(model_connection._proxy(OPENAI), 'http://127.0.0.1:7890')
        self.assertEqual(self.asked, [])

    def test_a_script_that_cannot_be_read_leaves_the_direct_way(self):
        failure = OSError()
        failure.winerror = 12167
        with patch.object(proxy_script, '_windows_says', side_effect=failure) as asked, self.assertLogs(proxy_script.log, 'WARNING') as said:
            self.assertIsNone(model_connection._proxy(OPENAI))
            self.assertIsNone(model_connection._proxy(DEEPSEEK))
        asked.assert_called_once()
        self.assertIn('12167', said.output[0])

    @unittest.skipUnless(os.name == 'nt', 'WinHTTP')
    def test_windows_fetches_and_runs_the_script(self):
        class Server(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-ns-proxy-autoconfig')
                self.send_header('Content-Length', str(len(SCRIPT)))
                self.end_headers()
                self.wfile.write(SCRIPT.encode())

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = f'http://127.0.0.1:{server.server_port}/proxy.pac'
        self.assertEqual(proxy_script._windows_says(address, 'https://api.openai.com/'), '127.0.0.1:10809')
        self.assertEqual(proxy_script._windows_says(address, 'https://api.deepseek.com/'), '')
        with self.assertRaises(OSError):
            proxy_script._windows_says('http://127.0.0.1:9/proxy.pac', 'https://api.anthropic.com/')
