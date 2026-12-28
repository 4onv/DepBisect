import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Outcome


class JsonErrorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.good = self.write("good.txt", "pkg==1.0\n")
        self.bad = self.write("bad.txt", "pkg==2.0\n")
        self.malformed = self.write("malformed.txt", "pkg==1.0\npkg>=2\n")
        self.missing = str(self.root / "missing")

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def run_main(self, *argv):
        """Return the exit code, stdout, stderr and whether a runner was created."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("depbisect.__main__.Runner") as runner, \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            runner.return_value.return_value = (Outcome.PASS, "test exit 0")
            try:
                code = main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue(), runner.called

    def bisect(self, *options, good=None, project=None):
        return ["bisect", good or self.good, self.bad, "--project", project or str(self.root),
                *options, "--test", "python", "test.py"]

    def probe(self, *options, snapshot=None):
        return ["probe", snapshot or self.good, "--project", str(self.root),
                *options, "--test", "python", "test.py"]

    def cases(self):
        offline = ("--execute", "--wheelhouse", str(self.root))
        return [
            ("malformed pin, diff", "snapshot", "malformed.txt:2: expected an exact",
             ["diff", self.good, self.malformed]),
            ("malformed pin, bisect", "snapshot", "malformed.txt:2: expected an exact",
             self.bisect(*offline, good=self.malformed)),
            ("malformed pin, probe", "snapshot", "malformed.txt:2: expected an exact",
             self.probe(*offline, snapshot=self.malformed)),
            ("missing snapshot, diff", "path", "missing", ["diff", self.good, self.missing]),
            ("missing snapshot, probe", "path", "missing", self.probe(*offline, snapshot=self.missing)),
            ("snapshot is a directory", "path", "", ["diff", self.good, str(self.root)]),
            ("missing wheelhouse", "path", "--wheelhouse must be a directory",
             self.bisect("--execute", "--wheelhouse", self.missing)),
            ("missing project", "path", "--project must be", self.bisect(*offline, project=self.missing)),
            ("candidate exists", "path", "must name a new file",
             self.bisect(*offline, "--write-candidate", self.good)),
            ("candidate parent missing", "path", "parent directory must exist",
             self.bisect(*offline, "--write-candidate", str(Path(self.missing) / "out.txt"))),
            ("missing interpreter", "path", "--python must point to",
             self.probe(*offline, "--python", self.missing)),
            ("no permission to execute", "usage", "--execute", self.bisect("--allow-index")),
            ("no package source", "usage", "--wheelhouse", self.probe("--execute")),
            ("bad budget", "usage", "budget must be >= 2", self.bisect(*offline, "--budget", "1")),
            ("bad timeout", "usage", "finite number", self.probe(*offline, "--timeout", "nan")),
            ("option of another command", "usage", "unrecognized arguments", ["diff", self.good, self.bad, "--execute"]),
            ("missing argument", "usage", "required", ["diff", self.good]),
            ("unknown command", "usage", "invalid choice", ["frobnicate"]),
            ("test arguments for diff", "usage", "unexpected test arguments",
             ["diff", self.good, self.bad, "--", "-q"]),
        ]

    def with_flag(self, argv):
        # Right after the command, so the flag never follows "--".
        return [argv[0], "--json-errors", *argv[1:]]

    def test_invalid_input_is_one_json_object_and_runs_no_probe(self):
        for label, category, text, argv in self.cases():
            with self.subTest(label):
                code, stdout, stderr, started = self.run_main(*self.with_flag(argv))
                self.assertEqual((code, stderr, started), (2, "", False))
                report = json.loads(stdout)
                self.assertEqual(list(report), ["error"])
                self.assertEqual(list(report["error"]), ["category", "message", "exit_code"])
                self.assertEqual(report["error"]["category"], category)
                self.assertEqual(report["error"]["exit_code"], 2)
                self.assertIn(text, report["error"]["message"])

    def test_default_errors_stay_on_stderr_with_the_same_message(self):
        for label, _, _, argv in self.cases():
            with self.subTest(label):
                message = json.loads(self.run_main(*self.with_flag(argv))[1])["error"]["message"]
                code, stdout, stderr, started = self.run_main(*argv)
                self.assertEqual((code, stdout, started), (2, "", False))
                self.assertTrue(stderr.startswith("usage: "))
                self.assertTrue(stderr.endswith(f"error: {message}\n"))

    def test_shortened_flag_reports_json_too(self):
        missing_wheelhouse = self.probe("--execute", "--wheelhouse", self.missing)
        for argv in (["diff", self.good, self.malformed], ["diff", self.good], missing_wheelhouse):
            full = self.run_main(*self.with_flag(argv))
            self.assertIn("error", json.loads(full[1]))
            for flag in ("--json-", "--json-e", "--json-err", "--json-error"):
                with self.subTest(command=argv[0], flag=flag):
                    self.assertEqual(self.run_main(argv[0], flag, *argv[1:]), full)
        # Before the command the flag is unknown, but it still shows what the caller reads.
        code, stdout, stderr, _ = self.run_main("--json-err", "diff")
        self.assertEqual((code, stderr), (2, ""))
        self.assertEqual(json.loads(stdout)["error"]["category"], "usage")

    def test_json_flag_alone_keeps_errors_on_stderr(self):
        code, stdout, stderr, _ = self.run_main("diff", self.good, self.malformed, "--json")
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("malformed.txt:2: expected an exact", stderr)

    def test_project_subdir_error_is_a_path_error(self):
        argv = self.probe("--execute", "--allow-index", "--json-errors", "--project-subdir", "missing")
        with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as caught:
            main(argv)
        self.assertEqual(caught.exception.code, 2)
        error = json.loads(output.getvalue())["error"]
        self.assertEqual(error["category"], "path")
        self.assertIn("--project-subdir", error["message"])

    def test_flag_after_the_separator_belongs_to_the_test_command(self):
        code, stdout, stderr, _ = self.run_main(*self.probe("--execute"), "--", "--json-errors")
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("provide --wheelhouse", stderr)

    def test_flag_does_not_change_valid_output(self):
        argv = ["diff", self.good, self.bad, "--json"]
        self.assertEqual(self.run_main(*argv), self.run_main(*argv, "--json-errors"))
        # UNKNOWN exits 2 as well, but it is a result and not an error.
        with patch("depbisect.__main__.Runner") as runner, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            runner.return_value.return_value = (Outcome.UNKNOWN, "dependency check timed out")
            self.assertEqual(main(self.probe("--execute", "--allow-index", "--json", "--json-errors")), 2)
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertNotIn("error", report)


if __name__ == "__main__":
    unittest.main()
