"""Shared test setup. Refuses to run unless VLLM_UI_DATA_DIR points the UI's
data dir away from the real ui/data (make test-ui sets it)."""

import os
import shutil

if not os.environ.get("VLLM_UI_DATA_DIR"):
    raise SystemExit("set VLLM_UI_DATA_DIR (run the tests with `make test-ui`)")
os.environ.setdefault("UI_PASSWORD", "test")

import state  # noqa: E402  (after the guard)


def reset_data_dir() -> None:
    shutil.rmtree(state.DATA_DIR, ignore_errors=True)
    state.DATA_DIR.mkdir(parents=True)
