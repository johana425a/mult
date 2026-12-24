"""A proxy program that takes the whole computer answers every name itself, and every page looked private.

Clash and others do that with addresses of 198.18.0.0/15. The Host has the same
rule: integration/harness/test/public_web_fetch.test.mjs.
"""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from deeptutor.tools import web_fetch

KNOWN = {"page.test": ["93.184.216.34"], "trap.test": ["93.184.216.34", "192.168.1.1"]}


class NameService(BaseHTTPRequestHandler):
    def do_GET(self):
        name = parse_qs(urlsplit(self.path).query)["name"][0]
        self.server.asked.append(name)
        rows = [{"type": 5, "data": "elsewhere.test."}, *({"type": 1, "data": ip} for ip in KNOWN.get(name, []))]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"Status": 0, "Answer": rows}).encode())

    def log_message(self, *_args):
        pass


class WebPagesBehindAProxy(unittest.TestCase):
    def setUp(self):
        web_fetch._real_addresses.cache_clear()
        self.service = ThreadingHTTPServer(("127.0.0.1", 0), NameService)
        self.service.asked = []
        self.addCleanup(self.service.server_close)
        self.addCleanup(self.service.shutdown)
        threading.Thread(target=self.service.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.service.server_port}/resolve"
        environment = patch.dict("os.environ", {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
        environment.start()
        self.addCleanup(environment.stop)

    def refused(self, host, *, found="198.18.0.5", services=None):
        look = socket.getaddrinfo

        def answered(name, *rest, **more):
            return look(name, *rest, **more) if name == "127.0.0.1" else [(2, 1, 6, "", (found, 0))]

        with (
            patch.object(socket, "getaddrinfo", answered),
            patch.object(web_fetch, "_NAME_SERVICES", services or (self.address,)),
        ):
            return web_fetch._is_disallowed_host(host)

    def test_a_name_service_says_where_the_page_is(self):
        self.assertFalse(self.refused("page.test"))
        self.assertTrue(self.refused("trap.test"), "one private address is enough")
        self.assertTrue(self.refused("router.home.arpa"), "only this network knows it")
        self.assertTrue(self.refused("198.18.0.5"))
        self.assertFalse(self.refused("Page.test"))
        self.assertEqual(["page.test", "trap.test", "router.home.arpa"], self.service.asked)

    def test_no_name_service_is_asked_without_such_a_program(self):
        self.assertFalse(self.refused("page.test", found="93.184.216.34"))
        self.assertTrue(self.refused("page.test", found="192.168.1.1"))
        self.assertEqual([], self.service.asked)

    def test_a_service_that_is_off_is_not_remembered(self):
        self.assertTrue(self.refused("page.test", services=("http://127.0.0.1:9/resolve",)))
        self.assertFalse(self.refused("page.test", services=("http://127.0.0.1:9/resolve", self.address)))

    def test_everything_else_goes_on_while_a_name_is_looked_up(self):
        """The whole learning service stood still for as long as the look-up took."""

        def slow(_host):
            time.sleep(0.5)
            return True

        async def longest_pause():
            page = asyncio.create_task(web_fetch.fetch_url_as_markdown("http://page.test/", host_validator=slow))
            longest, last = 0.0, time.monotonic()
            while not page.done():
                await asyncio.sleep(0.01)
                longest, last = max(longest, time.monotonic() - last), time.monotonic()
            self.assertFalse((await page).ok)
            return longest

        self.assertLess(asyncio.run(longest_pause()), 0.3)


if __name__ == "__main__":
    unittest.main()
