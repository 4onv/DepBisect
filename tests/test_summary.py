import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Outcome


class SavedSummary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.good = self.root / "good.txt"
        self.bad = self.root / "bad.txt"
        self.good.write_text("removed==1\n")
        self.bad.write_text("added==2\n")
        self.path = self.root / "private report.json"

    def report(self, outcomes, *, same=False, budget=4, repeats=1):
        output = io.StringIO()
        args = ["bisect", str(self.good), str(self.good if same else self.bad)]
        args += ["--project", str(self.root), "--wheelhouse", str(self.root)]
        args += ["--budget", str(budget), "--repeats", str(repeats)]
        args += ["--execute", "--json", "--test", "python"]
        with (
            patch("depbisect.__main__.Runner") as runner,
            contextlib.redirect_stdout(output),
        ):
            runner.return_value.side_effect = [
                (Outcome(value), "/private/subprocess.log") for value in outcomes
            ]
            main(args)
        return json.loads(output.getvalue())

    def render(self, report):
        self.path.write_text(json.dumps(report))
        output = io.StringIO()
        with (
            patch("depbisect.__main__.Runner") as runner,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(main(["summarize", str(self.path)]), 0)
            runner.assert_not_called()
        return output.getvalue()

    def test_found_uses_only_public_fields(self):
        report = self.report(["PASS", "FAIL", "PASS", "PASS"])
        report["next_step"] = "private command"
        report["command"] = ["/private/bin/test"]
        text = self.render(report)
        self.assertIn("`FOUND`", text)
        self.assertIn("4 attempts", text)
        self.assertIn("PASS 3, FAIL 1, UNKNOWN 0", text)
        self.assertIn("Reported as 1-minimal", text)
        self.assertIn("Failing subset (2 of 2)", text)
        self.assertIn("| `added` | absent | `2` |", text)
        self.assertIn("| `removed` | `1` | absent |", text)
        self.assertNotIn("private", text)
        self.assertEqual(self.render(report), text)

    def test_partial_distinguishes_unknown_and_skipped_removals(self):
        text = self.render(self.report(["PASS", "FAIL", "UNKNOWN"], budget=3))
        self.assertIn("`PARTIAL`", text)
        self.assertIn("3 attempts", text)
        self.assertIn("UNKNOWN 1", text)
        self.assertIn("UNKNOWN without `added`", text)
        self.assertIn("Budget exhausted before removing `removed`", text)
        self.assertNotIn("private", text)

    def test_boundary_statuses_and_repeats(self):
        for status, report in (
            ("NO_CHANGES", self.report(["PASS"], same=True)),
            ("BASELINE_NOT_PASSING", self.report(["UNKNOWN"])),
            ("REGRESSION_NOT_REPRODUCED", self.report(["PASS", "PASS"])),
        ):
            with self.subTest(status=status):
                text = self.render(report)
                self.assertIn(f"`{status}`", text)
                self.assertNotIn("Reported as 1-minimal", text)
                self.assertNotIn("| Package |", text)
        untested = self.render(self.report([], budget=2, repeats=3))
        self.assertIn("0 attempts", untested)
        self.assertIn("No baseline attempt", untested)
        no_bad = self.render(self.report(["PASS", "PASS"], budget=2, repeats=2))
        self.assertIn("No attempt on the changed snapshot", no_bad)
        mixed = self.render(self.report(["PASS", "PASS", "FAIL", "PASS"], repeats=2))
        self.assertIn("PASS 3, FAIL 1, UNKNOWN 0", mixed)
        self.assertIn("Mixed outcomes", mixed)

    def test_invalid_reports_exit_two_without_echoing_input(self):
        report = self.report(["PASS", "FAIL", "PASS", "PASS"])
        mixed = self.report(
            ["PASS", "PASS", "FAIL", "FAIL"] + ["PASS"] * 4, budget=8, repeats=2
        )
        mixed["trials"][3]["outcome"] = "PASS"
        mixed["summary"]["outcomes"].update(PASS=7, FAIL=1)
        for data in (
            "{invalid",
            "[]",
            "null",
            '{"status": "PASS"}',
            json.dumps(mixed),
            json.dumps(report).replace('"flat"', '"unknown"'),
            json.dumps(report).replace('"flat"', '"uv"', 1),
            json.dumps(report).replace('"removed"', '"ADDED"'),
            json.dumps(dict(report, status="private")),
            json.dumps(dict(report, trials=[None])),
            json.dumps(dict(report, one_minimal=False)),
            json.dumps(dict(report, summary={})),
            json.dumps(dict(report, summary=dict(report["summary"], probes=0))),
            json.dumps(report).replace('"added"', '"/private/cmd"'),
            json.dumps(report).replace('"2"', '"`private`"'),
        ):
            with self.subTest(data=data):
                self.path.write_text(data)
                error, output = io.StringIO(), io.StringIO()
                with (
                    contextlib.redirect_stderr(error),
                    contextlib.redirect_stdout(output),
                    self.assertRaises(SystemExit) as exc,
                ):
                    main(["summarize", str(self.path)])
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("invalid bisect report", error.getvalue())
                self.assertNotIn("private", error.getvalue())
                self.assertEqual(output.getvalue(), "")
