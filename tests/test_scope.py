import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Outcome, read_pins


class ScopedBisect(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        good, bad = root / "good.txt", root / "bad.txt"
        good.write_text("old-lib==1\nother==1\nstable==1\n")
        bad.write_text("new-lib==2\nother==2\nstable==1\n")
        self.target = root / "candidate.txt"
        self.args = ["bisect", str(good), str(bad), "--project", temp.name,
                     "--wheelhouse", temp.name, "--execute", "--test", "python"]

    def run_cli(self, *args):
        def probe(changes):
            names = {c.name for c in changes}
            return (Outcome.FAIL if {"old-lib", "new-lib"} <= names else Outcome.PASS, "test")

        output = io.StringIO()
        with patch("depbisect.__main__.Runner", return_value=probe), contextlib.redirect_stdout(output):
            code = main(self.args + list(args))
        return code, output.getvalue()

    def test_interaction_keeps_other_pins_at_baseline(self):
        code, output = self.run_cli("--include", "Old_Lib", "--include", "new.lib",
                                    "--include", "OLD--lib", "--json", "--write-candidate", str(self.target))
        self.assertEqual(code, 0)
        report = json.loads(output)
        self.assertEqual(report["scope"], {"included": ["new-lib", "old-lib"], "total_changes": 3})
        self.assertEqual(report["summary"]["candidate_changes"], 2)
        self.assertTrue(report["one_minimal"])
        self.assertEqual(read_pins(self.target), {"new-lib": "2", "other": "1", "stable": "1"})
        for trial in report["trials"]:
            self.assertNotIn("other", [c["name"] for c in trial["changes"]])

    def test_selected_changes_do_not_reproduce_the_failure(self):
        code, output = self.run_cli("--include", "old-lib", "--json")
        self.assertEqual(code, 2)
        report = json.loads(output)
        self.assertEqual(report["status"], "REGRESSION_NOT_REPRODUCED")
        self.assertNotIn("bad snapshot", report["next_step"])
        self.assertIn("--include", report["next_step"])
        _, text = self.run_cli("--include", "Old_Lib")
        self.assertIn("Search limited to old-lib", text)

    def test_invalid_unknown_or_unchanged_package_stops_before_probing(self):
        for name, reason in [("bad/name", "package name"), ("missing", "no change"), ("stable", "no change")]:
            errors = io.StringIO()
            with (self.subTest(name=name), patch("depbisect.__main__.Runner") as runner,
                  contextlib.redirect_stderr(errors)):
                with self.assertRaises(SystemExit) as exc:
                    main(self.args + ["--include", "old-lib", "--include", name])
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("--include", errors.getvalue())
                self.assertIn(reason, errors.getvalue())
                runner.assert_not_called()

    def test_selected_changes_skipped_for_lack_of_budget(self):
        code, output = self.run_cli("--include", "old-lib", "--budget", "3",
                                    "--repeats", "2", "--json")
        self.assertEqual(code, 2)
        report = json.loads(output)
        self.assertEqual(report["boundary_evidence"], "NOT_ATTEMPTED")
        self.assertIn("--budget", report["next_step"])
        self.assertNotIn("bad snapshot", report["next_step"].lower())

    def test_default_search_includes_every_change(self):
        code, output = self.run_cli("--json")
        self.assertEqual(code, 0)
        report = json.loads(output)
        self.assertNotIn("scope", report)
        self.assertEqual(report["summary"]["candidate_changes"], 3)
