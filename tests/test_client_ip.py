# client_ip: which address counts as the visitor's, with and without a trusted proxy.
# The state folder is a scratch one, so importing web.app never writes a .env into the repository.
import os
import tempfile
import unittest
from types import SimpleNamespace

_scratch = tempfile.mkdtemp(prefix="miso-test-state-")
os.environ["MISO_STATE_DIR"] = _scratch
os.environ.setdefault("MISO_SECRET_KEY", "x" * 43 + "=")

try:
    from web import app as web_app
except Exception as e:   # the web dependencies are not installed
    web_app = None
    IMPORT_ERROR = e


def fake_request(peer, **headers):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers)


@unittest.skipUnless(web_app, "web.app needs the server requirements installed")
class ClientIpTests(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop("MISO_TRUSTED_PROXIES", None)

    def tearDown(self):
        os.environ.pop("MISO_TRUSTED_PROXIES", None)
        if self._saved is not None:
            os.environ["MISO_TRUSTED_PROXIES"] = self._saved

    def test_direct_peer_is_the_address(self):
        self.assertEqual(web_app.client_ip(fake_request("203.0.113.9")), "203.0.113.9")

    def test_forwarded_header_from_an_unlisted_peer_is_ignored(self):
        req = fake_request("203.0.113.9", **{"x-forwarded-for": "198.51.100.1"})
        self.assertEqual(web_app.client_ip(req), "203.0.113.9")

    def test_cloudflare_header_from_localhost(self):
        req = fake_request("127.0.0.1", **{"cf-connecting-ip": "198.51.100.7"})
        self.assertEqual(web_app.client_ip(req), "198.51.100.7")

    def test_listed_proxy_gives_the_last_forwarded_entry(self):
        os.environ["MISO_TRUSTED_PROXIES"] = "172.28.0.0/24"
        req = fake_request("172.28.0.3", **{"x-forwarded-for": "6.6.6.6, 198.51.100.1"})
        self.assertEqual(web_app.client_ip(req), "198.51.100.1")

    def test_listed_proxy_without_a_header_gives_the_proxy(self):
        os.environ["MISO_TRUSTED_PROXIES"] = "172.28.0.3"
        self.assertEqual(web_app.client_ip(fake_request("172.28.0.3")), "172.28.0.3")

    def test_bad_entries_are_skipped(self):
        os.environ["MISO_TRUSTED_PROXIES"] = "nonsense, 172.28.0.0/24"
        req = fake_request("172.28.0.3", **{"x-forwarded-for": "not-an-address, 198.51.100.1"})
        self.assertEqual(web_app.client_ip(req), "198.51.100.1")
        req = fake_request("172.28.0.3", **{"x-forwarded-for": "garbage"})
        self.assertEqual(web_app.client_ip(req), "172.28.0.3")

    def test_state_folder_holds_the_env_file(self):
        self.assertEqual(web_app.STATE_ROOT, _scratch)


if __name__ == "__main__":
    unittest.main()
