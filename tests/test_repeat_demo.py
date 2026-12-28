"""Exercise the real offline demo in Actions, or locally with DEPBISECT_RUN_DEMO=1."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.runner import Runner


class RepeatDemo(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("DEPBISECT_RUN_DEMO") == "1",
        "set DEPBISECT_RUN_DEMO=1 to run the slow fresh-venv demo",
    )
    def test_stable_interaction(self):
        demo = Path(__file__).resolve().parents[1] / "demo"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            builder = shutil.copy(demo / "make_wheels.py", root)
            subprocess.run([sys.executable, builder], check=True, stdout=subprocess.DEVNULL)

            # Count real executions independently of the JSON report.
            output = io.StringIO()
            with patch.object(Runner, "__call__", autospec=True, side_effect=Runner.__call__) as probes:
                with contextlib.redirect_stdout(output):
                    code = main([
                        "bisect", str(root / "good.txt"), str(root / "bad.txt"),
                        "--project", str(demo / "project"), "--wheelhouse", str(root / "wheelhouse"),
                        "--execute", "--json", "--repeats", "2", "--budget", "32",
                        "--test", "python", "test_regression.py",
                    ])

        self.assertEqual(code, 0, output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "FOUND")
        self.assertTrue(report["one_minimal"])
        self.assertCountEqual([c["name"] for c in report["changes"]], ["dbdemo-alpha", "dbdemo-beta"])
        self.assertEqual(report["runtime"]["index_mode"], "offline")

        summary = report["summary"]
        trials = report["trials"]
        groups = report["repeated_candidates"]
        self.assertEqual(summary["repeats"], 2)
        self.assertEqual(summary["outcomes"]["UNKNOWN"], 0)
        self.assertEqual(summary["probes"], probes.call_count)
        self.assertEqual(len(trials), probes.call_count)
        self.assertTrue(groups)
        self.assertEqual(len(trials), 2 * len(groups))
        for i, group in enumerate(groups):
            self.assertEqual(group["trial_indices"], [2 * i, 2 * i + 1])
            self.assertIn(group["outcome"], ("PASS", "FAIL"))
            for index in group["trial_indices"]:
                self.assertEqual(trials[index]["changes"], group["changes"])
                self.assertEqual(trials[index]["outcome"], group["outcome"])
