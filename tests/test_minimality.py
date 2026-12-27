import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Outcome


class MinimalityTests(unittest.TestCase):
    def run_bisect(self, budget, unknown=False, text=False):
        calls = []

        def probe(changes):
            names = tuple(c.name for c in changes)
            calls.append(names)
            if names == ("a", "b"):
                return Outcome.FAIL, "regression"
            if unknown and names == ("b",):
                return Outcome.UNKNOWN, "missing wheel"
            return Outcome.PASS, "ok"

        with tempfile.TemporaryDirectory() as directory:
            good, bad = Path(directory) / "good.txt", Path(directory) / "bad.txt"
            good.write_text("a==1\nb==1\n")
            bad.write_text("a==2\nb==2\n")
            stdout = io.StringIO()
            with patch("depbisect.__main__.Runner", return_value=probe), contextlib.redirect_stdout(stdout):
                code = main(["bisect", str(good), str(bad), "--project", directory,
                             "--wheelhouse", directory, "--execute", "--budget", str(budget),
                             *([] if text else ["--json"]), "--test", "python", "test.py"])
        self.assertEqual(calls, [(), ("a", "b"), ("b",), ("a",)][:budget])
        self.assertEqual(code, 0 if budget == 4 and not unknown else 2)
        return stdout.getvalue() if text else json.loads(stdout.getvalue())

    def test_budget_only(self):
        report = self.run_bisect(2)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["budget_skipped_removals"], ["a", "b"])
        self.assertEqual(report["unknown_removals"], [])
        self.assertEqual(report["summary"]["outcomes"]["UNKNOWN"], 0)
        self.assertEqual(report["summary"]["unknown_reasons"], {})
        self.assertEqual(len(report["trials"]), 2)
        self.assertIn("budget", report["next_step"])
        self.assertNotIn("UNKNOWN", report["next_step"])
        self.assertIn("Removals skipped (budget exhausted): a, b", self.run_bisect(2, text=True))

    def test_cached_unknown_and_skipped_removal(self):
        report = self.run_bisect(3, unknown=True)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["unknown_removals"], ["a"])
        self.assertEqual(report["budget_skipped_removals"], ["b"])
        self.assertEqual(report["summary"]["unknown_reasons"], {"missing wheel": 1})
        self.assertEqual(len(report["trials"]), 3)
        self.assertIn("UNKNOWN", report["next_step"])
        self.assertIn("budget", report["next_step"])
        text = self.run_bisect(3, unknown=True, text=True)
        self.assertIn("Removals returning UNKNOWN: a", text)
        self.assertIn("Removals skipped (budget exhausted): b", text)

    def test_full_cache_at_budget(self):
        for unknown in (True, False):
            with self.subTest(unknown=unknown):
                report = self.run_bisect(4, unknown=unknown)
                self.assertEqual(report["status"], "PARTIAL" if unknown else "FOUND")
                self.assertEqual(report["one_minimal"], not unknown)
                self.assertEqual(report["unknown_removals"], ["a"] if unknown else [])
                self.assertEqual(report["budget_skipped_removals"], [])
                self.assertNotIn("budget", report["next_step"])
