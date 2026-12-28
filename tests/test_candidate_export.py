import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Outcome, read_pins
from depbisect import lockfiles


class CandidateExport(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.good = self.root / "good.txt"
        self.bad = self.root / "bad.txt"
        self.target = self.root / "candidate.txt"
        self.good.write_text("keep==1\nremove==1\nupdate==1\n")
        self.bad.write_text("add==2\nkeep==1\nupdate==2\n")

    def run_cli(self, probe, target=None, extra=()):
        target = self.target if target is None else target
        output = io.StringIO()
        with patch("depbisect.__main__.Runner", return_value=probe), contextlib.redirect_stdout(output):
            code = main(["bisect", str(self.good), str(self.bad),
                         "--project", str(self.root), "--wheelhouse", str(self.root),
                         "--execute", "--write-candidate", str(target), "--json",
                         *extra, "--test", "python", "test.py"])
        return code, json.loads(output.getvalue())

    def test_found_complete_pins(self):
        def probe(changes):
            return (Outcome.FAIL if {"add", "remove"} <= {c.name for c in changes}
                    else Outcome.PASS, "test")
        code, report = self.run_cli(probe)
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "FOUND")
        self.assertEqual(read_pins(self.target), {"add": "2", "keep": "1", "update": "1"})
        expected = b"add==2\nkeep==1\nupdate==1\n"
        self.assertEqual(self.target.read_bytes(), expected)
        self.assertEqual(report["candidate_export"], {
            "status": "WRITTEN", "package_count": 3, "one_minimal": True, "format": "flat-pins",
            "snapshot_sha256": hashlib.sha256(expected).hexdigest()})
        self.assert_replay_hash(report, expected)

    def assert_replay_hash(self, report, expected):
        output = io.StringIO()
        with patch("depbisect.__main__.Runner") as runner, contextlib.redirect_stdout(output):
            runner.return_value.return_value = (Outcome.FAIL, "test")
            self.assertEqual(main(["probe", str(self.target), "--project", str(self.root),
                                   "--wheelhouse", str(self.root), "--execute", "--json",
                                   "--test", "python", "test.py"]), 1)
        replay = json.loads(output.getvalue())
        digest = hashlib.sha256(expected).hexdigest()
        self.assertEqual(report["candidate_export"]["snapshot_sha256"], digest)
        self.assertEqual(replay["inputs"]["snapshot_sha256"], digest)

    def test_empty_snapshot_hash(self):
        self.good.write_text("remove==1\n")
        self.bad.write_bytes(b"")
        code, report = self.run_cli(lambda c: (Outcome.FAIL if c else Outcome.PASS, "test"))
        self.assertEqual(code, 0)
        self.assertEqual(self.target.read_bytes(), b"")
        self.assertEqual(report["candidate_export"]["package_count"], 0)
        self.assert_replay_hash(report, b"")

    def test_text_report_hash(self):
        output = io.StringIO()
        probe = lambda c: (Outcome.FAIL if c else Outcome.PASS, "test")
        with patch("depbisect.__main__.Runner", return_value=probe), contextlib.redirect_stdout(output):
            self.assertEqual(main(["bisect", str(self.good), str(self.bad),
                                   "--project", str(self.root), "--wheelhouse", str(self.root),
                                   "--execute", "--write-candidate", str(self.target),
                                   "--test", "python", "test.py"]), 0)
        digest = hashlib.sha256(self.target.read_bytes()).hexdigest()
        self.assertIn(f"Candidate snapshot SHA-256: {digest}", output.getvalue())

    def test_partial_observed_but_not_minimal(self):
        code, report = self.run_cli(lambda c: (Outcome.FAIL if c else Outcome.PASS, "test"), extra=("--budget","2"))
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(read_pins(self.target), read_pins(self.bad))
        self.assertFalse(report["candidate_export"]["one_minimal"])
        self.assert_replay_hash(report, self.target.read_bytes())

    def test_no_candidate_when_boundary_failure_or_unknown(self):
        for probe, status in [
            (lambda c: (Outcome.FAIL, "test"), "BASELINE_NOT_PASSING"),
            (lambda c: (Outcome.PASS, "test"), "REGRESSION_NOT_REPRODUCED"),
            (lambda c: (Outcome.UNKNOWN if c else Outcome.PASS, "test"), "REGRESSION_NOT_REPRODUCED"),
        ]:
            with self.subTest(status=status):
                code, report = self.run_cli(probe)
                self.assertEqual(code, 2)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["candidate_export"]["status"], "NOT_WRITTEN")
                self.assertNotIn("snapshot_sha256", report["candidate_export"])
                self.assertFalse(self.target.exists())

    def test_no_changes(self):
        self.bad.write_text(self.good.read_text())
        code, report = self.run_cli(lambda c: (Outcome.PASS, "test"))
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "NO_CHANGES")
        self.assertFalse(self.target.exists())
        self.assertNotIn("snapshot_sha256", report["candidate_export"])

    def test_existing_file_never_overwritten(self):
        self.target.write_text("preserve me")
        with patch("builtins.print") as printed, contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as exc:
            self.run_cli(lambda c: self.fail("must not run probes"))
        printed.assert_not_called()
        self.assertEqual(exc.exception.code, 2)
        self.assertEqual(self.target.read_text(), "preserve me")

    def test_target_created_during_probes_never_overwritten(self):
        def probe(changes):
            self.target.write_text("concurrent writer")
            return (Outcome.FAIL if changes else Outcome.PASS, "test")
        with patch("builtins.print") as printed, contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as exc:
            self.run_cli(probe)
        printed.assert_not_called()
        self.assertEqual(exc.exception.code, 2)
        self.assertEqual(self.target.read_text(), "concurrent writer")

    @unittest.skipUnless(lockfiles.tomllib, "uv lock parsing requires Python 3.11")
    def test_uv_projection(self):
        fixtures = Path(__file__).parent / "fixtures"
        self.good = fixtures / "good.uv.lock"
        self.bad = fixtures / "bad.uv.lock"
        code, report = self.run_cli(lambda c: (Outcome.FAIL if c else Outcome.PASS, "test"))
        self.assertEqual(code, 0)
        self.assertEqual(read_pins(self.target), {"certifi": "2025.8.3", "idna": "3.11"})
        self.assertIn("not uv sync", report["reproducibility_note"])
        self.assert_replay_hash(report, b"certifi==2025.8.3\nidna==3.11\n")


if __name__ == "__main__":
    unittest.main()
