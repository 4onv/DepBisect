import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.lockfiles import Snapshot

try:
    import packaging.version
except ImportError:
    packaging = None


class VersionComparison(unittest.TestCase):
    def compare(self, good, bad, *flags, expected=0):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("old.txt", "new.txt")]
            for path, text in zip(paths, (good, bad)):
                path.write_text(text, encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                if expected == 2:
                    with self.assertRaises(SystemExit) as caught:
                        main(["diff", *map(str, paths), "--json", *flags])
                    self.assertEqual(caught.exception.code, 2)
                    self.assertEqual(out.getvalue(), "")
                    return err.getvalue()
                self.assertEqual(main(["diff", *map(str, paths), "--json", *flags]), expected)
            return json.loads(out.getvalue())

    def test_optional_dependency_only_needed_when_requested(self):
        with patch.dict(sys.modules, {"packaging.version": None}):
            self.assertEqual(len(self.compare("a==1.0", "a==1.0.0")), 1)
            self.assertIn("packaging", self.compare("a==1", "a==2", "--pep440", expected=2))

    @unittest.skipUnless(packaging, "requires the pep440 extra")
    def test_semantic_diff_keeps_original_pins_and_distinct_releases(self):
        before = "a==1.0\nb==1.0+cpu\nc==2rc1\nd==1\n"
        after = "a==1.0.0\nb==1.0+gpu\nc==2\ne==4\n"
        self.assertEqual(len(self.compare(before, after)), 5)
        changes = self.compare(before, after, "--pep440")
        self.assertEqual([c["name"] for c in changes], ["b", "c", "d", "e"])
        self.assertEqual(changes[0]["before"], "1.0+cpu")
        self.assertEqual(self.compare("a==1.0", "a==1.0.0", "--pep440"), [])

    @unittest.skipUnless(packaging, "requires the pep440 extra")
    def test_invalid_even_if_unchanged(self):
        error = self.compare("a==legacy", "a==legacy", "--pep440", expected=2)
        # The flat reader can reject the version before comparison starts.
        self.assertIn("PEP 440 version", error)

    @unittest.skipUnless(packaging, "requires the pep440 extra")
    def test_comparison_validates_unchanged_pins_in_parsed_snapshots(self):
        snapshot = Snapshot({"a": "legacy"}, "flat")
        with patch("depbisect.__main__.read_snapshot_with_hash", return_value=(snapshot, "")):
            error = self.compare("", "", "--pep440", expected=2)
        self.assertIn("invalid PEP 440 version in a==legacy", error)

    @unittest.skipUnless(packaging, "requires the pep440 extra")
    def test_equivalent_pins_still_show_a_role_change(self):
        old = Snapshot({"lib": "1.0"}, "uv", direct_dependencies=frozenset())
        new = Snapshot({"lib": "1"}, "uv", direct_dependencies=frozenset({"lib"}))
        with patch("depbisect.__main__.read_snapshot_with_hash", side_effect=[(old, ""), (new, "")]):
            changes = self.compare("", "", "--pep440", "--detailed")
        self.assertEqual(changes, [dict(name="lib", before="1.0", after="1",
                                       before_role="transitive", after_role="direct")])
