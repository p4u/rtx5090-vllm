"""Connect section: pi models.json, agent prompt, node install command and the public installer."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import zlib

import app
import connect
import nodes
import pirepo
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
        for path in ("/api/connect/pi-models", "/api/connect/agent-prompt", "/api/connect/node-install",
                     "/api/connect/pi-extension"):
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


class EnrichModelsTest(unittest.TestCase):
    def test_known_keys_get_limits_unknown_stay_bare(self):
        listing = {"object": "list", "data": [{"id": "a", "object": "model"}, {"id": "gpt-4"}, "junk"]}
        out = connect.enrich_models(listing, PI, PROVIDER)
        a = out["data"][0]
        self.assertEqual((a["context_window"], a["context_length"], a["max_model_len"], a["max_tokens"]),
                         (1000, 1000, 1000, 32768))
        self.assertEqual((a["input_modalities"], a["reasoning"], a["pi"]), (["text", "image"], True, PI["a"]))
        self.assertEqual(out["data"][1], {"id": "gpt-4"})
        self.assertEqual(out["pi_provider"], {"api": "openai-completions",
                                              "compat": {"supportsDeveloperRole": False}})
        self.assertNotIn("apiKey", json.dumps(out))
        self.assertNotIn("pi_provider", connect.enrich_models({"data": []}, {}, {}))


class PiExtensionTest(ConnectCase):
    def test_command_installs_from_this_host_and_writes_private_config(self):
        tok = self.create()
        cmd = self.call("GET", f"/api/connect/pi-extension?token={tok['id']}").json()["command"]
        ph = self.call("GET", "/api/connect/pi-extension").json()["command"]
        self.assertTrue(cmd.startswith("pi install https://vllm.example.com/pi/rtx5090-vllm.git && "))
        self.assertIn("umask 077", cmd)
        cfg = json.loads(cmd.split("printf '%s\\n' '")[1].split("' >")[0])
        self.assertEqual(cfg, {"url": "https://vllm.example.com", "apiKey": tok["secret"]})
        self.assertIn("PASTE-AN-API-TOKEN", ph)

    def test_repo_is_public_and_clones_with_git(self):
        self.assertEqual(self.call("GET", "/pi/rtx5090-vllm.git/nope").status_code, 404)
        files = pirepo.build(vllm_mgr.REPO_DIR)
        for path, data in files.items():                      # no session needed
            self.assertEqual(self.call("GET", f"/pi/rtx5090-vllm.git/{path}").content, data)
        for path, data in files.items():                      # each loose object is named by its hash
            if path.startswith("objects/") and "/info/" not in path:
                self.assertEqual(hashlib.sha1(zlib.decompress(data)).hexdigest(), path[8:10] + path[11:])

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_repo_clones_with_git(self):
        files = pirepo.build(vllm_mgr.REPO_DIR)
        with tempfile.TemporaryDirectory() as d:              # git reads the same files from disk
            bare = Path(d, "r.git")
            for path, data in files.items():
                (bare / path).parent.mkdir(parents=True, exist_ok=True)
                (bare / path).write_bytes(data)
            subprocess.run(["git", "clone", "-q", f"file://{bare}", f"{d}/w"], check=True,
                           env={**os.environ, "GIT_ALLOW_PROTOCOL": "file"})
            subprocess.run(["git", "-C", f"{d}/w", "fsck", "--strict"], check=True, capture_output=True)
            ts = vllm_mgr.REPO_DIR / "pi/rtx5090-vllm.ts"
            self.assertEqual(Path(d, "w/pi/rtx5090-vllm.ts").read_bytes(), ts.read_bytes())
            pkg = json.loads(Path(d, "w/package.json").read_text())
            self.assertEqual(pkg["pi"]["extensions"], ["./pi/rtx5090-vllm.ts"])
            self.assertNotIn("peerDependencies", pkg)

    def test_command_runs_in_a_shell(self):
        cmd = connect.pi_extension_command("https://example.com/r", "https://h.example/v1", "it's $x")
        with tempfile.TemporaryDirectory() as home:
            sh = cmd.replace("pi install", "true", 1)
            subprocess.run(["bash", "-c", sh], check=True, env={"HOME": home, "PATH": os.environ["PATH"]})
            p = Path(home, ".pi/agent/rtx5090-vllm.json")
            self.assertEqual(json.loads(p.read_text()), {"url": "https://h.example", "apiKey": "it's $x"})
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)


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
