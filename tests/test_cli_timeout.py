import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Outcome


class CliTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.good = self.root / "good.txt"
        self.bad = self.root / "bad.txt"
        self.good.write_text("pkg==1.0\n")
        self.bad.write_text("pkg==2.0\n")

    def _base_args(self, timeout):
        return [
            "bisect",
            str(self.good),
            str(self.bad),
            "--project",
            str(self.root),
            "--wheelhouse",
            str(self.root),
            "--execute",
            f"--timeout={timeout}",
            "--json",
            "--test",
            "python",
            "test.py",
        ]

    def test_runtime_metadata_does_not_change_probes(self):
        from depbisect import __version__
        histories = []
        for mode in ("offline", "allow-index"):
            args = self._base_args("1.5")
            if mode == "allow-index":
                args.insert(3, "--allow-index")
            history = []
            histories.append(history)

            def probe(changes):
                history.append(list(changes))
                return (Outcome.FAIL if changes else Outcome.PASS, "test")

            with patch("depbisect.__main__.Runner", return_value=probe), \
                    patch("depbisect.__main__.platform") as system, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                system.python_version.return_value = "3.12.0"
                system.python_implementation.return_value = "CPython"
                system.system.return_value = "Linux"
                system.machine.return_value = "aarch64"
                self.assertEqual(main(args), 0)
            self.assertEqual(json.loads(output.getvalue())["runtime"], {
                "depbisect_version": __version__, "python_version": "3.12.0",
                "python_implementation": "CPython", "os": "Linux",
                "architecture": "aarch64", "index_mode": mode,
            })
        self.assertTrue(histories[0])
        self.assertEqual(*histories)

    def test_rejects_non_finite_and_nonpositive_timeouts_before_runner(self):
        for raw in ("nan", "NaN", "inf", "+inf", "-inf", "Infinity", "0", "-0", "-1", "-0.5"):
            with self.subTest(timeout=raw):
                stderr = io.StringIO()
                with patch("depbisect.__main__.Runner") as runner_cls, contextlib.redirect_stderr(stderr):
                    with self.assertRaises(SystemExit) as exc:
                        main(self._base_args(raw))
                self.assertEqual(exc.exception.code, 2)
                runner_cls.assert_not_called()
                self.assertIn("finite", stderr.getvalue())

    def test_accepts_finite_positive_fractional_timeout(self):
        for raw, expected in (("0.25", 0.25), ("1.5", 1.5)):
            with self.subTest(timeout=raw):
                stdout = io.StringIO()
                probe = lambda changes: (Outcome.FAIL if changes else Outcome.PASS, "test")
                with patch("depbisect.__main__.Runner", return_value=probe) as runner_cls, \
                        contextlib.redirect_stdout(stdout):
                    code = main(self._base_args(raw))
                self.assertEqual(code, 0)
                runner_cls.assert_called_once()
                self.assertEqual(runner_cls.call_args.args[4], expected)
                self.assertEqual(json.loads(stdout.getvalue())["status"], "FOUND")


if __name__ == "__main__":
    unittest.main()
