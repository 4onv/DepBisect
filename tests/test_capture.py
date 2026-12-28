import contextlib
from importlib import metadata
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import read_pins


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def distribution(self, folder, name, version):
        path = self.root / (folder + ".dist-info")
        path.mkdir()
        (path / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n", encoding="utf-8")
        return metadata.Distribution.at(path)

    def test_sorted_pins_round_trip_without_importing_packages(self):
        items = [self.distribution("one", "Zed.Lib", "1.0.0+cpu"),
                 self.distribution("two", "Alpha_Beta", "2!1.0rc1")]
        for order in (items, items[::-1]):
            out = io.StringIO()
            with patch.object(metadata, "distributions", return_value=order), contextlib.redirect_stdout(out):
                self.assertEqual(main(["capture"]), 0)
            self.assertEqual(out.getvalue(), "alpha-beta==2!1.0rc1\nzed-lib==1.0.0+cpu\n")
            path = self.root / "snapshot.txt"
            path.write_text(out.getvalue(), encoding="utf-8")
            self.assertEqual(read_pins(path), {"alpha-beta": "2!1.0rc1", "zed-lib": "1.0.0+cpu"})

    def test_bad_metadata_never_writes_a_partial_snapshot(self):
        good = self.distribution("good", "Alpha-Beta", "1")
        for index, (name, version, message) in enumerate([
            ("alpha.beta", "2", "duplicate"), ("", "1", "name"),
            ("bad name", "1", "name"), ("other", "", "version"), ("other", ">=3", "version"),
            ("other", "1 # comment", "version"),
        ]):
            with self.subTest(name=name, version=version):
                items = [good, self.distribution(str(index), name, version)]
                out, err = io.StringIO(), io.StringIO()
                with patch.object(metadata, "distributions", return_value=items), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                        self.assertRaises(SystemExit) as caught:
                    main(["capture"])
                self.assertEqual(caught.exception.code, 2)
                self.assertIn(message, err.getvalue().lower())
                self.assertEqual(out.getvalue(), "")

    def test_unexpected_arguments_do_not_capture(self):
        with patch.object(metadata, "distributions") as discover, \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            main(["capture", "--", "extra"])
        self.assertEqual(caught.exception.code, 2)
        discover.assert_not_called()

    def test_clean_interpreter(self):
        # Disable site packages and ignore PYTHONPATH. Only the source tree is visible.
        result = subprocess.run([sys.executable, "-E", "-S", "-m", "depbisect", "capture"],
                                cwd=Path(__file__).resolve().parents[1], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
