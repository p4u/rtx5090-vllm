"""Session-gated /api/tokens*: validation, secrets, rotate, delete. Same isolation as test_proxy:
stubbed upstream, mock transport, TestClient never entered."""

import json
import unittest
from unittest import mock

import httpx

import helpers
import app
import state
import tokens
from fastapi.testclient import TestClient
from test_proxy import Upstream, _stub_upstream


class ApiCase(unittest.TestCase):
    def setUp(self):
        helpers.reset_data_dir()
        st = state.load()                                 # fresh install: one "default"
        app.store = tokens.Store(st["tokens"], state.DATA_DIR / "usage.json")
        app._upstream = _stub_upstream
        self.up = Upstream()
        self.up.json({"data": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        app.client = httpx.AsyncClient(transport=httpx.MockTransport(self.up))
        self.http = TestClient(app.app)
        self.texts = []
        self.assertEqual(self.http.post("/auth/login", json={"password": "test"}).status_code, 200)

    def call(self, method, path, **kw):
        r = self.http.request(method, path, **kw)
        self.texts.append(r.text)
        return r

    def v1(self, secret, path="/v1/models"):
        return self.http.get(path, headers={"Authorization": f"Bearer {secret}"})

    def create(self, **fields):
        r = self.call("POST", "/api/tokens", json={"name": "pi laptop", **fields})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        return r.json()

    def tearDown(self):
        key = state.load()["upstream_key"]
        for t in self.texts:
            self.assertNotIn(key, t)


class TokensApiTest(ApiCase):
    def test_needs_a_session(self):
        self.http.cookies.clear()
        self.assertEqual(self.http.get("/api/tokens").status_code, 401)

    def test_list_never_returns_secrets(self):
        made = self.create()
        r = self.call("GET", "/api/tokens")
        body = r.json()
        self.assertIn("Europe/Madrid", body["timezones"])
        self.assertEqual(len(body["tokens"]), 2)
        for t in body["tokens"]:
            self.assertNotIn("secret", t)
            self.assertEqual(t["status"], "active")
        self.assertNotIn(made["secret"], r.text)
        for t in state.load()["tokens"]:
            self.assertNotIn(t["secret"], r.text)
        listed = [t for t in body["tokens"] if t["id"] == made["id"]][0]
        self.assertEqual(listed["prefix"], made["secret"][:10])

    def test_show_secret(self):
        made = self.create()
        r = self.call("GET", f"/api/tokens/{made['id']}/secret")
        self.assertEqual((r.json()["secret"], r.headers["cache-control"]), (made["secret"], "no-store"))
        self.assertEqual(self.call("GET", "/api/tokens/tok_nope/secret").status_code, 404)

    def test_deeply_nested_body_is_422(self):
        r = self.call("POST", "/api/tokens", content=b"[" * 100000)
        self.assertEqual(r.status_code, 422)

    def test_validation_422_names_the_field(self):
        w = {"days": [1], "start": "10:00", "end": "11:00"}
        cases = [({"tz": "Mars/Base"}, "tz"),
                 ({"tz": []}, "tz"),
                 ({"windows": [{**w, "start": "25:00"}]}, "windows[0].start"),
                 ({"windows": [{**w, "days": []}]}, "windows[0].days"),
                 ({"windows": [{**w, "end": "10:00"}]}, "windows[0].end"),
                 ({"colour": "red"}, "colour"),
                 ({"rate_per_min": -5}, "rate_per_min")]
        made = self.create()
        for body, field in cases:
            with self.subTest(field=field):
                r = self.call("POST", "/api/tokens", json={"name": "x", **body})
                self.assertEqual(r.status_code, 422)
                self.assertTrue(r.json()["detail"].startswith(field + ":"), r.json())
                r = self.call("PATCH", f"/api/tokens/{made['id']}", json=body)
                self.assertEqual(r.status_code, 422)
        self.assertEqual(len(state.load()["tokens"]), 2)
        self.assertEqual(self.call("POST", "/api/tokens", content=b"{").status_code, 422)

    def test_patch_is_a_shallow_merge(self):
        made = self.create(windows=[{"days": [5, 6], "start": "00:00", "end": "24:00"}],
                           quota={"period": "day", "tokens": 9}, rate_per_min=5)
        r = self.call("PATCH", f"/api/tokens/{made['id']}",
                      json={"windows": [{"days": [0], "start": "09:00", "end": "10:00"}],
                            "enabled": False})
        self.assertNotIn("secret", r.json())
        saved = [t for t in state.load()["tokens"] if t["id"] == made["id"]][0]
        self.assertEqual(saved["windows"], [{"days": [0], "start": "09:00", "end": "10:00"}])
        self.assertEqual((saved["rate_per_min"], saved["quota"]["tokens"], saved["enabled"]),
                         (5, 9, False))
        self.assertEqual(self.v1(made["secret"]).json()["error"]["code"], "token_disabled")

    def test_rotate_keeps_identity_and_usage(self):
        made = self.create(rate_per_min=100, note="n")
        self.assertEqual(self.v1(made["secret"]).status_code, 200)
        r = self.call("POST", f"/api/tokens/{made['id']}/rotate")
        self.assertEqual(r.headers["cache-control"], "no-store")
        new = r.json()["secret"]
        self.assertEqual(self.v1(made["secret"]).status_code, 401)
        self.assertEqual(self.v1(new).status_code, 200)
        listed = [t for t in self.call("GET", "/api/tokens").json()["tokens"]
                  if t["id"] == made["id"]][0]
        self.assertEqual((listed["name"], listed["rate_per_min"], listed["note"]),
                         ("pi laptop", 100, "n"))
        self.assertEqual(listed["usage"]["requests"], 2)

    def test_delete(self):
        made = self.create()
        self.assertEqual(self.v1(made["secret"]).status_code, 200)
        self.assertEqual(self.call("DELETE", f"/api/tokens/{made['id']}").status_code, 200)
        self.assertEqual(self.v1(made["secret"]).status_code, 401)
        self.assertNotIn(made["id"], app.store.usage)
        self.assertEqual(self.call("DELETE", f"/api/tokens/{made['id']}").status_code, 404)

    def test_token_cap(self):
        with mock.patch.object(tokens, "MAX_TOKENS", 2):
            self.create()
            r = self.call("POST", "/api/tokens", json={"name": "third"})
            self.assertEqual(r.status_code, 422)

    def test_usage_and_requests(self):
        made = self.create()
        self.v1(made["secret"])
        b = self.call("GET", f"/api/tokens/usage?range=7d&token={made['id']}").json()["buckets"]
        self.assertEqual(len(b), 168)
        self.assertEqual(b[-1][1], 1)
        self.assertEqual(self.call("GET", "/api/tokens/usage?range=1y").status_code, 422)
        self.assertEqual(self.call("GET", "/api/tokens/requests?limit=0").status_code, 422)

    def test_hostile_path_is_logged_as_data(self):
        path = "/v1/<img src=x onerror=alert(1)>" + "a" * 300
        r = self.http.get(path + "?k=secret", headers={"Authorization": "Bearer bogus-bearer-123"})
        self.assertEqual(r.status_code, 401)
        r = self.call("GET", "/api/tokens/requests?limit=5")
        entry = r.json()["requests"][0]
        self.assertIsNone(entry["token_id"])
        self.assertEqual(entry["path"], path[:200])
        self.assertEqual(entry["reason"], "invalid_api_key")
        self.assertNotIn("k=secret", r.text)
        self.assertNotIn("bogus-bearer", r.text)

    def test_old_token_endpoints_are_gone(self):
        self.assertEqual(self.call("GET", "/api/token").status_code, 404)
        self.assertEqual(self.call("POST", "/api/token/renew").status_code, 404)

    def test_damaged_state_at_runtime(self):
        made = self.create()
        good = state.STATE_FILE.read_bytes()
        state.STATE_FILE.write_text("{")
        try:
            http = TestClient(app.app, raise_server_exceptions=False)
            http.cookies = self.http.cookies
            r = http.patch(f"/api/tokens/{made['id']}", json={"note": "x"})
            self.assertEqual(r.status_code, 500)
            self.assertEqual(state.STATE_FILE.read_text(), "{")
            self.assertEqual(self.v1(made["secret"]).status_code, 200)   # store keeps serving
        finally:
            state.STATE_FILE.write_bytes(good)


class LaunchKeyTest(ApiCase):
    def test_ui_launch_passes_upstream_key(self):
        seen = {}

        async def start(key, args, bind=None, api_key=None):
            seen["api_key"] = api_key
        with mock.patch.object(app.vllm_mgr, "parse_run_sh", return_value={"m": {}}), \
                mock.patch.object(app.launcher, "busy", return_value=False), \
                mock.patch.object(app.launcher, "start", start):
            r = self.call("POST", "/api/models/m/start", json={"overrides": {}})
        self.assertEqual(r.status_code, 200, r.text)
        st = state.load()
        self.assertEqual(seen["api_key"], st["upstream_key"])
        self.assertNotIn(seen["api_key"], [t["secret"] for t in st["tokens"]])
        self.assertEqual(st["last_model"], "m")


if __name__ == "__main__":
    unittest.main()
