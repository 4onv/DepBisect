import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Outcome


class ProgressTests(unittest.TestCase):
    def run_bisect(self, *options):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good, bad = root / "good.txt", root / "bad.txt"
            good.write_text("a==1\nb==1\n")
            bad.write_text("a==2\nb==2\n")
            stdout, stderr = io.StringIO(), io.StringIO()
            starts = []

            def probe(changes):
                starts.append(stderr.getvalue().splitlines())
                if len(changes) == 2:
                    return Outcome.FAIL, "test exit 1"
                return Outcome.PASS, "test exit 0"

            with patch("depbisect.__main__.Runner", return_value=probe), \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                main(["bisect", str(good), str(bad), "--project", directory,
                      "--wheelhouse", directory, "--execute", "--json", *options,
                      "--test", "python", "private_test.py"])
            return json.loads(stdout.getvalue()), stderr.getvalue().splitlines(), starts

    def test_cached_minimality_checks_are_silent(self):
        report, lines, starts = self.run_bisect("--progress", "--budget", "8")
        self.assertEqual(report["status"], "FOUND")
        self.assertEqual(report["summary"]["probes"], 4)
        self.assertEqual(len(starts), 4)
        expected = []
        for i, size in enumerate((0, 2, 1, 1), 1):
            label = f"Probe {i}/8 (changes={size})"
            expected.append(f"{label} started")
            self.assertEqual(starts[i - 1], expected)
            result = "FAIL: test exit 1" if size == 2 else "PASS: test exit 0"
            expected.append(f"{label} {result}")
        self.assertEqual(lines, expected)

    def test_budget_does_not_emit_phantom_probes(self):
        report, lines, starts = self.run_bisect("--progress", "--budget", "2")
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(len(starts), 2)
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[-1], "Probe 2/2 (changes=2) FAIL: test exit 1")

    def test_progress_is_opt_in(self):
        default, lines, _ = self.run_bisect()
        enabled, _, _ = self.run_bisect("--progress")
        self.assertEqual(lines, [])
        self.assertEqual(default, enabled)
