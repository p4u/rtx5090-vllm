"""Connect section: pi models.json, agent prompt, node install command and the public installer."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app
import connect
import nodes
import vllm_mgr
from test_api import ApiCase

PROVIDER = {"baseUrl": "http://localhost:8090/v1", "api": "openai-completions",
            "apiKey": "placeholder-key", "compat": {"supportsDeveloperRole": False}}
PI = {k: {"id": k, "name": f"Model {k}", "reasoning": k == "a", "input": ["text", "image"] if k == "a" else ["text"],
          "contextWindow": 1000 * i, "maxTokens": 32768}
      for i, k in enumerate(["a", "b", "c"], 1)}
KEY = "k" * 40


class ConnectCase(ApiCase):
    def setUp(self):
        super().setUp()
        self.keys = ["c", "zzz", "a"]                       # zzz is not in pi.models.json
        for p in (mock.patch.object(vllm_mgr, "pi_models", lambda: PI),
                  mock.patch.object(vllm_mgr, "pi_provider", lambda: PROVIDER),
                  mock.patch.object(app, "_served_keys", self._served),
                  mock.patch.object(app, "UI_DOMAIN", "https://vllm.example.com"),
                  mock.patch.object(nodes.HUB, "key", None)):
            p.start()
            self.addCleanup(p.stop)

    async def _served(self):
        return self.keys


class GateTest(ConnectCase):
    def test_session_gated(self):
        self.http.cookies.clear()
        for path in ("/api/connect/pi-models", "/api/connect/agent-prompt", "/api/connect/node-install"):
            self.assertEqual(self.http.get(path).status_code, 401, path)


class PiModelsTest(ConnectCase):
    def test_filters_by_served_keys_in_pi_order_with_secret(self):
        tok = self.create()
        r = self.call("GET", f"/api/connect/pi-models?token={tok['id']}")
        self.assertIn('filename="models.json"', r.headers["content-disposition"])
        prov = r.json()["providers"]["vllm"]
        self.assertEqual([m["id"] for m in prov["models"]], ["a", "c"])
        self.assertEqual(prov["apiKey"], tok["secret"])
        self.assertEqual(prov["baseUrl"], "https://vllm.example.com/v1")
        self.assertEqual(prov["api"], "openai-completions")

    def test_placeholder_without_or_with_unknown_token(self):
        for q in ("", "?token=tok_nope"):
            prov = self.call("GET", "/api/connect/pi-models" + q).json()["providers"]["vllm"]
            self.assertEqual(prov["apiKey"], "placeholder-key")

    def test_request_origin_without_public_base(self):
        with mock.patch.object(app, "UI_DOMAIN", ""):
            prov = self.call("GET", "/api/connect/pi-models").json()["providers"]["vllm"]
        self.assertEqual(prov["baseUrl"], "http://testserver/v1")


class PromptTest(ConnectCase):
    def test_contains_base_key_and_models(self):
        tok = self.create()
        p = self.call("GET", f"/api/connect/agent-prompt?token={tok['id']}").json()["prompt"]
        for s in ("https://vllm.example.com/v1", tok["secret"], "a:", "c:", "Model a",
                  "context 1000", "image input: yes", "reasoning: no"):
            self.assertIn(s, p)
        self.assertNotIn("zzz", p)
        self.assertLess(len(p.splitlines()), 60)

    def test_placeholder_key(self):
        p = self.call("GET", "/api/connect/agent-prompt").json()["prompt"]
        self.assertIn(connect.KEY_PLACEHOLDER, p)


class NodeInstallTest(ConnectCase):
    def get(self, q=""):
        return self.call("GET", "/api/connect/node-install" + q)

    def test_disabled_without_key(self):
        b = self.get().json()
        self.assertFalse(b["enabled"])
        self.assertIsNone(b["command"])
        self.assertIn("CLUSTER_KEY", b["reason"])

    def test_disabled_without_https_base(self):
        with mock.patch.object(nodes.HUB, "key", KEY), mock.patch.object(app, "UI_DOMAIN", ""):
            self.assertIn("UI_DOMAIN", self.get().json()["reason"])

    def test_command_shape(self):
        with mock.patch.object(nodes.HUB, "key", KEY):
            self.assertEqual(self.get().json()["command"],
                             f"curl -fsSL https://vllm.example.com/node/install.sh | NODE_CLUSTER_KEY={KEY} bash -s --")
            self.assertTrue(self.get("?name=gpu-2").json()["command"].endswith("bash -s -- gpu-2"))
            for bad in ("local", "Bad", "-x", "a" * 33, "a b"):
                self.assertEqual(self.get("?name=" + bad).status_code, 422, bad)


class InstallScriptTest(ConnectCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(connect, "origin_remote", lambda d: "https://github.com/o/r.git")
        p.start()
        self.addCleanup(p.stop)

    def test_public_secret_free_and_valid_bash(self):
        tok = self.create()
        with mock.patch.object(nodes.HUB, "key", KEY):
            self.http.cookies.clear()
            r = self.http.get("/node/install.sh")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"].split(";")[0], "text/x-shellscript")
        for secret in (KEY, tok["secret"]):
            self.assertNotIn(secret, r.text)
        self.assertIn("https://github.com/o/r.git", r.text)
        self.assertIn("MASTER=https://vllm.example.com\n", r.text)
        with tempfile.NamedTemporaryFile("w", suffix=".sh") as f:
            f.write(r.text)
            f.flush()
            done = subprocess.run(["bash", "-n", f.name], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_fails_clearly_without_repo_url(self):
        with mock.patch.object(connect, "origin_remote", lambda d: None), \
                mock.patch.dict(os.environ, {"NODE_REPO_URL": ""}):
            self.assertEqual(self.http.get("/node/install.sh").status_code, 500)
        with mock.patch.object(connect, "origin_remote", lambda d: None), \
                mock.patch.dict(os.environ, {"NODE_REPO_URL": "https://h/x.git"}):
            self.assertIn("https://h/x.git", self.http.get("/node/install.sh").text)


class OriginRemoteTest(unittest.TestCase):
    def url(self, u):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".git").mkdir()
            (Path(d) / ".git" / "config").write_text(
                f'[core]\n\tbare = false\n[remote "origin"]\n\turl = {u}\n\tfetch = +refs/*\n')
            return connect.origin_remote(Path(d))

    def test_conversion(self):
        self.assertEqual(self.url("git@github.com:o/r.git"), "https://github.com/o/r.git")
        self.assertEqual(self.url("ssh://git@github.com/o/r.git"), "https://github.com/o/r.git")
        self.assertEqual(self.url("https://github.com/o/r.git"), "https://github.com/o/r.git")
        self.assertIsNone(connect.origin_remote(Path("/nonexistent")))
