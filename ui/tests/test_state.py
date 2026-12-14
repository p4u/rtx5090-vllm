import json
import os
import stat
import unittest

import helpers
import state


class MigrationTest(unittest.TestCase):
    """AC6: migration of the single api_token, fresh installs, damaged state."""

    def setUp(self):
        helpers.reset_data_dir()

    def write(self, obj_or_text):
        text = obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text)
        state.STATE_FILE.write_text(text)
        os.chmod(state.STATE_FILE, 0o644)

    def test_api_token_becomes_unrestricted_token(self):
        old = {"api_token": "old-secret", "session_secret": "s", "overrides": {"m": {}},
               "last_model": "m", "serve_bind": {"host": None, "port": 9}}
        self.write(old)
        st = state.load()
        self.assertNotIn("api_token", st)
        self.assertEqual(len(st["tokens"]), 1)
        tok = st["tokens"][0]
        self.assertEqual((tok["name"], tok["secret"], tok["enabled"], tok["tz"]),
                         ("default (migrated)", "old-secret", True, "UTC"))
        for k in ("expires", "windows", "rate_per_min", "max_concurrent", "quota"):
            self.assertIsNone(tok[k])
        self.assertTrue(st["upstream_key"])
        self.assertNotEqual(st["upstream_key"], "old-secret")
        for k in ("session_secret", "overrides", "last_model", "serve_bind"):
            self.assertEqual(st[k], old[k])
        self.assertEqual(json.loads(state.BACKUP_FILE.read_text()), old)
        for p in (state.STATE_FILE, state.BACKUP_FILE):
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_second_load_changes_nothing(self):
        self.write({"api_token": "old-secret", "session_secret": "s"})
        state.load()
        before = state.STATE_FILE.read_bytes(), state.BACKUP_FILE.read_bytes()
        state.load()
        self.assertEqual((state.STATE_FILE.read_bytes(), state.BACKUP_FILE.read_bytes()), before)

    def test_fresh_install(self):
        st = state.load()
        self.assertEqual([t["name"] for t in st["tokens"]], ["default"])
        self.assertTrue(st["tokens"][0]["secret"].startswith("sk-vl-"))
        self.assertFalse(state.BACKUP_FILE.exists())
        before = state.STATE_FILE.read_bytes()
        state.load()
        self.assertEqual(state.STATE_FILE.read_bytes(), before)

    def test_stray_api_token_after_migration_is_left_alone(self):
        self.write({"tokens": [], "api_token": "x"})
        self.assertEqual(state.load()["api_token"], "x")

    def test_damaged_state_raises_and_is_not_rewritten(self):
        for bad in ("{", "[]", '{"tokens": {}}'):
            with self.subTest(bad=bad):
                self.write(bad)
                with self.assertRaises(state.StateError):
                    state.load()
                self.assertEqual(state.STATE_FILE.read_text(), bad)
                self.assertFalse(state.BACKUP_FILE.exists())


class MutateTest(unittest.TestCase):
    def setUp(self):
        helpers.reset_data_dir()

    def test_mutate_saves_and_a_raising_fn_saves_nothing(self):
        state.mutate(lambda st: st.update(last_model="a"))
        self.assertEqual(state.load()["last_model"], "a")
        before = state.STATE_FILE.read_bytes()

        def boom(st):
            st["last_model"] = "b"
            raise ValueError
        with self.assertRaises(ValueError):
            state.mutate(boom)
        self.assertEqual(state.STATE_FILE.read_bytes(), before)

    def test_update(self):
        state.update(serve_bind={"host": None, "port": 1})
        self.assertEqual(state.load()["serve_bind"], {"host": None, "port": 1})


if __name__ == "__main__":
    unittest.main()
