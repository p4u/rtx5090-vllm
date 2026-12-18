"""Multi-domain UI_DOMAIN: parsing, per-request API base, plain-http redirect target."""

import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401  (data-dir guard)
import app
import domains

REPO = Path(__file__).resolve().parents[2]


def req(host):
    return SimpleNamespace(headers={"host": host} if host is not None else {})


class ParseTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(domains.parse(" a.example.com, b.example.org ,,a.example.com"),
                         ["a.example.com", "b.example.org"])
        self.assertEqual(domains.parse(""), [])

    def test_pick(self):
        d = ["a.example.com", "b.example.org"]
        self.assertEqual(domains.pick("B.Example.org:443", d), "b.example.org")
        self.assertEqual(domains.pick("evil.test", d), "a.example.com")
        self.assertEqual(domains.pick(None, d), "a.example.com")

    def test_bash_helper_matches(self):
        out = subprocess.run(
            ["bash", "-c", f'source {REPO}/domains.sh; ui_domains " a.example.com, b.example.org,,a.example.com "'],
            capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.split(), ["a.example.com", "b.example.org"])


class ApiBaseTest(unittest.TestCase):
    def base(self, host, domain="a.example.com, b.example.org", tls=True):
        with mock.patch.object(app, "UI_DOMAIN", domain), mock.patch.object(app, "UI_TLS_ACTIVE", tls):
            return app.public_api_base(None if host is False else req(host))

    def test_request_domain_or_primary(self):
        self.assertEqual(self.base("b.example.org"), "https://b.example.org/v1")
        self.assertEqual(self.base("B.EXAMPLE.ORG:443"), "https://b.example.org/v1")
        self.assertEqual(self.base("other.test"), "https://a.example.com/v1")
        self.assertEqual(self.base(False), "https://a.example.com/v1")

    def test_single_and_url_forms(self):
        self.assertEqual(self.base("x.test", "a.example.com"), "https://a.example.com/v1")
        self.assertEqual(self.base("x.test", "https://p.example.com/"), "https://p.example.com/v1")
        self.assertIsNone(self.base("x.test", ""))


class RedirectTest(unittest.IsolatedAsyncioTestCase):
    async def redirect(self, head, env_domain="a.example.com,b.example.org"):
        import serve
        out = []
        reader = mock.Mock()
        data = iter(head.encode().split(b"\n"))
        first = next(data)
        reader.read = mock.AsyncMock(return_value=first[:1])
        rest = [first[1:] + b"\n"] + [l + b"\n" for l in data]
        reader.readline = mock.AsyncMock(side_effect=rest + [b""] * 70)
        writer = mock.Mock(write=out.append, drain=mock.AsyncMock())
        writer.get_extra_info.return_value = None
        with mock.patch.object(serve, "DOMAINS", domains.parse(env_domain)):
            await serve._handle(reader, writer)
        return out[0].decode()

    async def test_target(self):
        r = await self.redirect("GET /x?y=1 HTTP/1.1\r\nHost: B.example.org:80\r\n\r\n")
        self.assertIn("Location: https://b.example.org/x?y=1", r)
        r = await self.redirect("GET /x HTTP/1.1\r\nHost: evil.test\r\n\r\n")
        self.assertIn("Location: https://a.example.com/x", r)


if __name__ == "__main__":
    unittest.main()
