import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

from depbisect.core import Outcome
from depbisect.runner import Runner


class RunnerTests(unittest.TestCase):
    def test_only_the_selected_nested_wheelhouse_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            nested = project / "fixtures" / "wheels"
            other = project / "other" / "wheels"
            external = root / "wheels"
            for folder in (nested, other, external):
                folder.mkdir(parents=True)
                (folder / "sample.whl").write_bytes(b"synthetic")
            (nested.parent / "keep.txt").write_text("keep")
            (project / "test.py").touch()

            for selected in (nested, external, project, None):
                with self.subTest(wheelhouse=selected):
                    runner = Runner({"example": "1"}, project, selected, ["python", "test.py"], 10)

                    def check_copy(args, *, cwd, **kwargs):
                        if "install" in args:
                            if selected is None:
                                self.assertNotIn("--find-links", args)
                            else:
                                self.assertEqual(args[args.index("--find-links") + 1], str(selected.resolve()))
                        self.assertTrue((cwd / "test.py").is_file())
                        self.assertEqual((cwd / "fixtures/keep.txt").read_text(), "keep")
                        self.assertEqual((cwd / "other/wheels/sample.whl").read_bytes(), b"synthetic")
                        self.assertEqual((cwd / "fixtures/wheels").exists(), selected != nested)
                        return CompletedProcess(args, 0)

                    with patch("depbisect.runner.venv.EnvBuilder.create"), \
                            patch("depbisect.runner.subprocess.run", side_effect=check_copy):
                        self.assertEqual(runner(()), (Outcome.PASS, "test exit 0"))
                    self.assertEqual((nested / "sample.whl").read_bytes(), b"synthetic")

    def test_temporary_directory_inside_project_is_not_copied(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            scratch = project / "scratch"
            scratch.mkdir(parents=True)
            (scratch / "keep.txt").write_text("keep")
            (project / "test.py").touch()
            runner = Runner({}, project, None, ["python", "test.py"], 10)

            def check_copy(args, *, cwd, **kwargs):
                self.assertTrue((cwd / "test.py").is_file())
                self.assertEqual((cwd / "scratch/keep.txt").read_text(), "keep")
                self.assertEqual(list((cwd / "scratch").iterdir()),
                                 [cwd / "scratch/keep.txt"])
                return CompletedProcess(args, 0)

            with patch("depbisect.runner.tempfile.tempdir", str(scratch)), \
                    patch("depbisect.runner.venv.EnvBuilder.create"), \
                    patch("depbisect.runner.subprocess.run", side_effect=check_copy):
                self.assertEqual(runner(()), (Outcome.PASS, "test exit 0"))

    def test_timeout_reasons_identify_the_phase_without_command_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            runner = Runner({"example": "1.0"}, project, root, ["python", "test.py"], 10)
            ok = CompletedProcess([], 0)
            timeout = TimeoutExpired("private command", 10, output=b"private output")
            for phase, results in [
                ("package installation", [timeout]),
                ("dependency check", [ok, timeout]),
                ("test command", [ok, ok, timeout]),
            ]:
                with self.subTest(phase=phase), patch("depbisect.runner.venv.EnvBuilder.create"), \
                        patch("depbisect.runner.subprocess.run", side_effect=results):
                    self.assertEqual(runner(()), (Outcome.UNKNOWN, f"{phase} timed out"))

    def test_probe_can_start_the_fresh_environment_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "check.py").write_text(
                "import os, sys\n"
                "from pathlib import Path\n"
                "assert sys.prefix != sys.base_prefix\n"
                "assert Path(sys.prefix).samefile(os.environ['VIRTUAL_ENV'])\n",
                encoding="utf-8",
            )
            runner = Runner({}, project, None, ["python", "check.py"], 30)
            self.assertEqual(runner(()), (Outcome.PASS, "test exit 0"))
