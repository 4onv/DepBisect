"""The opt-in residual search shares observations and a single execution budget."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.__main__ import main
from depbisect.core import Change, Outcome, SearchDeadline, isolate


CHANGES = tuple(Change(name, "1", "2") for name in "abcd")


def names(changes):
    return "".join(change.name for change in changes)


def independent(changes):
    selected = frozenset(change.name for change in changes)
    return Outcome.FAIL if {"a", "b"} <= selected or {"c", "d"} <= selected else Outcome.PASS


def search(oracle, budget=64, repeats=1, enabled=True):
    calls = []

    def probe(changes):
        calls.append(names(changes))
        return oracle(changes), "fixture"

    result = isolate(CHANGES, probe, budget, repeats=repeats, find_disjoint=enabled)
    return result, calls


class DisjointGroupsTests(unittest.TestCase):
    def assert_groups(self, result, groups, stop, residual):
        report = result.disjoint_search
        self.assertEqual([(names(group.changes), group.one_minimal) for group in report.groups], groups)
        self.assertEqual(report.stop_reason, stop)
        self.assertEqual(names(report.remaining_changes), residual)

    def test_two_independent_interacting_groups_and_unchanged_default(self):
        result, calls = search(independent)
        self.assert_groups(result, [("cd", True), ("ab", True)], "RESIDUAL_EMPTY", "")
        self.assertEqual(result.status, "FOUND")
        self.assertEqual(names(result.changes), "cd")
        self.assertEqual(calls, ["", "abcd", "cd", "d", "c", "ab", "b", "a"])
        self.assertEqual(calls.count(""), 1)
        default, default_calls = search(independent, enabled=False)
        self.assertIsNone(default.disjoint_search)
        self.assertEqual(default.changes, result.changes)
        self.assertEqual(default_calls, calls[:5])

    def test_one_interaction_residual_passes(self):
        def oracle(changes):
            return Outcome.FAIL if {"c", "d"} <= set(names(changes)) else Outcome.PASS
        result, calls = search(oracle)
        self.assert_groups(result, [("cd", True)], "RESIDUAL_PASS", "ab")
        self.assertEqual(calls[-1], "ab")

    def test_unknown_residual_is_not_pass_or_verified(self):
        def oracle(changes):
            return Outcome.UNKNOWN if names(changes) == "ab" else independent(changes)
        result, calls = search(oracle)
        self.assert_groups(result, [("cd", True)], "RESIDUAL_UNKNOWN", "ab")
        self.assertEqual(calls[-1], "ab")

    def test_unknown_second_minimality_is_partial_and_stops(self):
        def oracle(changes):
            return Outcome.UNKNOWN if names(changes) == "a" else independent(changes)
        result, calls = search(oracle)
        self.assert_groups(result, [("cd", True), ("ab", False)], "GROUP_NOT_VERIFIED", "ab")
        self.assertEqual(result.disjoint_search.groups[-1].unknown_removals, ("b",))
        self.assertEqual(result.disjoint_search.groups[-1].budget_skipped_removals, ())

    def test_budget_exhausted_before_residual_or_during_second_group(self):
        for budget, expected, stop in (
            (5, [("cd", True)], "BUDGET_EXHAUSTED"),
            (6, [("cd", True), ("ab", False)], "GROUP_NOT_VERIFIED"),
            (8, [("cd", True), ("ab", True)], "RESIDUAL_EMPTY"),
        ):
            with self.subTest(budget=budget):
                result, calls = search(independent, budget)
                self.assert_groups(result, expected, stop, "" if budget == 8 else "ab")
                self.assertEqual(len(calls), budget)
                self.assertEqual(len(result.trials), budget)
        result, _ = search(independent, 6)
        self.assertEqual(result.disjoint_search.groups[-1].budget_skipped_removals, ("a", "b"))

    def test_first_partial_or_no_boundary_failure_never_search_residual(self):
        result, calls = search(independent, 2)
        self.assert_groups(result, [("abcd", False)], "GROUP_NOT_VERIFIED", "abcd")
        self.assertEqual(calls, ["", "abcd"])
        result, calls = search(lambda _: Outcome.PASS)
        self.assert_groups(result, [], "FIRST_FAILURE_NOT_ESTABLISHED", "abcd")
        self.assertEqual(calls, ["", "abcd"])

    def test_repeats_reserve_complete_groups_and_reuse_cached_candidates(self):
        result, calls = search(independent, budget=11, repeats=2)
        self.assert_groups(result, [("cd", True)], "BUDGET_EXHAUSTED", "ab")
        self.assertEqual(len(calls), 10)
        self.assertEqual(calls[::2], ["", "abcd", "cd", "d", "c"])
        self.assertEqual(calls[::2], calls[1::2])
        result, calls = search(independent, budget=16, repeats=2)
        self.assert_groups(result, [("cd", True), ("ab", True)], "RESIDUAL_EMPTY", "")
        self.assertEqual(len(calls), 16)
        self.assertEqual(calls[::2], calls[1::2])

    def test_cli_json_text_and_first_candidate_export(self):
        def probe(changes):
            return independent(changes), "fixture"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good, bad, export = root / "good.txt", root / "bad.txt", root / "candidate.txt"
            good.write_text("a==1\nb==1\nc==1\nd==1\n")
            bad.write_text("a==2\nb==2\nc==2\nd==2\n")
            base = ["bisect", str(good), str(bad), "--project", directory,
                    "--wheelhouse", directory, "--execute", "--budget", "6"]
            def run(*options):
                out = io.StringIO()
                with patch("depbisect.__main__.Runner", return_value=probe), contextlib.redirect_stdout(out):
                    code = main([*base, *options, "--test", "python", "fixture.py"])
                self.assertEqual(code, 0)
                return out.getvalue()
            report = json.loads(run("--json", "--find-disjoint", "--write-candidate", str(export)))
            self.assertTrue(report["one_minimal"])
            self.assertFalse(report["disjoint_search"]["groups"][1]["one_minimal"])
            self.assertEqual(report["summary"]["probes"], 6)
            self.assertIn("not exclude", report["disjoint_search"]["note"])
            self.assertEqual(export.read_text(), "a==1\nb==1\nc==2\nd==2\n")
            self.assertNotIn("disjoint_search", json.loads(run("--json")))
            output = run("--find-disjoint")
            self.assertIn("Group 1: verified 1-minimal: True", output)
            self.assertIn("Group 2: verified 1-minimal: False", output)
            self.assertIn("GROUP_NOT_VERIFIED", output)


    def test_shared_deadline_does_not_reset_for_residual_groups(self):
        for seconds, repeats, budget, expected, stop, count in (
            (5.5, 1, 64, [("cd", True)], "TIME_BUDGET_EXHAUSTED", 6),
            (6.5, 1, 64, [("cd", True), ("ab", False)], "TIME_BUDGET_EXHAUSTED", 7),
            (8.5, 1, 64, [("cd", True), ("ab", True)], "RESIDUAL_EMPTY", 8),
            (10.5, 2, 64, [("cd", True)], "TIME_BUDGET_EXHAUSTED", 11),
            (12.5, 2, 64, [("cd", True), ("ab", False)], "TIME_BUDGET_EXHAUSTED", 13),
            (30, 2, 11, [("cd", True)], "BUDGET_EXHAUSTED", 10),
        ):
            with self.subTest(seconds=seconds, repeats=repeats, budget=budget):
                now = [0]
                deadline = SearchDeadline(seconds, clock=lambda: now[0])
                calls = []

                def probe(candidate):
                    self.assertGreater(deadline.remaining(), 0)
                    calls.append(names(candidate))
                    now[0] += 1
                    return independent(candidate), "fixture"

                result = isolate(CHANGES, probe, budget, repeats=repeats,
                                 find_disjoint=True, deadline=deadline)
                residual = "" if stop == "RESIDUAL_EMPTY" else "ab"
                self.assert_groups(result, expected, stop, residual)
                self.assertEqual(len(result.trials), count)
                self.assertEqual(len(calls), count)
                self.assertEqual(calls.count(""), repeats)
                if stop == "TIME_BUDGET_EXHAUSTED":
                    self.assertEqual(result.trials[-1].outcome, Outcome.UNKNOWN)

    def test_combined_cli_preserves_first_group_and_partial_repeat(self):
        now = [0]
        deadline = SearchDeadline(10.5, clock=lambda: now[0])

        def probe(candidate):
            now[0] += 1
            return independent(candidate), "fixture"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good, bad, export, saved = (root / n for n in ("good.txt", "bad.txt", "candidate.txt", "report.json"))
            good.write_text("a==1\nb==1\nc==1\nd==1\n")
            bad.write_text("a==2\nb==2\nc==2\nd==2\n")
            out = io.StringIO()
            with patch("depbisect.__main__.SearchDeadline", return_value=deadline), \
                 patch("depbisect.__main__.Runner", return_value=probe), contextlib.redirect_stdout(out):
                result = main(["bisect", str(good), str(bad), "--project", directory,
                               "--wheelhouse", directory, "--execute", "--budget", "64",
                               "--time-budget", "10.5", "--repeats", "2", "--find-disjoint",
                               "--json", "--write-candidate", str(export), "--test", "python"])
            report = json.loads(out.getvalue())
            self.assertEqual(result, 0)
            self.assertTrue(report["one_minimal"])
            self.assertEqual(report["disjoint_search"]["stop_reason"], "TIME_BUDGET_EXHAUSTED")
            self.assertEqual(len(report["disjoint_search"]["groups"]), 1)
            self.assertTrue(report["summary"]["time_budget_exhausted"])
            self.assertEqual(report["summary"]["probes"], 11)
            self.assertEqual(report["repeated_candidates"][-1]["outcome"], "UNKNOWN")
            self.assertEqual(report["repeated_candidates"][-1]["attempts"], 1)
            self.assertEqual(export.read_text(), "a==1\nb==1\nc==2\nd==2\n")
            saved.write_text(out.getvalue())
            from depbisect.summary import summarize
            self.assertIn("time budget exhausted", summarize(saved))
