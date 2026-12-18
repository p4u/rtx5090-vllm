import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (data-dir guard)
import vllm_mgr


class ParseRunShTest(unittest.TestCase):
    def test_min_ram_gib(self):
        m = vllm_mgr.parse_run_sh()
        self.assertEqual(m["qwen4-uncensored"]["min_ram_gib"], 26)
        self.assertEqual(m["deepseek-uncensored"]["min_ram_gib"], 64)
        self.assertEqual(m["qwen38-flash-next"]["min_ram_gib"], 70)
        for k, v in m.items():
            if k not in ("qwen4-uncensored", "deepseek-uncensored", "qwen38-flash-next"):
                self.assertIsNone(v["min_ram_gib"], k)


class HostHwTest(unittest.TestCase):
    def test_parses_meminfo_and_disk(self):
        with tempfile.TemporaryDirectory() as d:
            mi = Path(d) / "meminfo"
            mi.write_text("MemTotal:       126823428 kB\nMemFree: 1 kB\nMemAvailable:   52428800 kB\n")
            hw = vllm_mgr.host_hw(Path(d), mi)
        self.assertEqual(hw["ram_total_gib"], 120.9)
        self.assertEqual(hw["ram_available_gib"], 50.0)
        self.assertGreater(hw["disk_free_gib"], 0)
        self.assertGreaterEqual(hw["cpu"], 1)

    def test_missing_meminfo_gives_none(self):
        hw = vllm_mgr.host_hw(Path("/nonexistent"), Path("/nonexistent/meminfo"))
        self.assertIsNone(hw["ram_total_gib"])
        self.assertIsNone(hw["ram_available_gib"])
        self.assertIsNone(hw["disk_free_gib"])


class GpuStatsTest(unittest.TestCase):
    LINE = "12, 1024, 32607, 45, 100.5, 575.00, NVIDIA GeForce RTX 5090\n"

    def run_stats(self, rc, out, **kw):
        run = mock.AsyncMock(return_value=(rc, out, ""))
        with mock.patch.object(vllm_mgr, "_run", run):
            return asyncio.run(vllm_mgr.gpu_stats(**kw)), run.call_args[0][0]

    def test_parses_name_and_execs_in_container(self):
        g, cmd = self.run_stats(0, self.LINE)
        self.assertEqual(g["name"], "NVIDIA GeForce RTX 5090")
        self.assertEqual(g["memory_total_mib"], 32607.0)
        self.assertEqual(cmd[:4], ["docker", "exec", "vllm", "nvidia-smi"])

    def test_local_mode_and_failures(self):
        g, cmd = self.run_stats(0, self.LINE, container=None)
        self.assertEqual(cmd[0], "nvidia-smi")
        self.assertIsNotNone(g)
        self.assertIsNone(self.run_stats(1, "")[0])
        self.assertIsNone(self.run_stats(0, "garbage")[0])


if __name__ == "__main__":
    unittest.main()
