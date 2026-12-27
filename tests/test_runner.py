import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import patch

from depbisect.core import Outcome
from depbisect.runner import Runner


class RunnerTests(unittest.TestCase):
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
