import contextlib
from collections import Counter
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from depbisect.core import Change, Outcome, isolate
from depbisect.__main__ import main


class RepeatedProbes(unittest.TestCase):
    changes = (Change('a', '1', '2'), Change('b', '1', '2'))

    def test_alternating_failure_is_not_verified(self):
        calls = Counter()
        def oracle(changes):
            calls[changes] += 1
            return (Outcome.FAIL if changes and calls[changes] % 2 else Outcome.PASS), 'test'
        result = isolate(self.changes, oracle, repeats=2)
        self.assertEqual(result.status, 'REGRESSION_NOT_REPRODUCED')
        self.assertFalse(result.one_minimal)
        self.assertEqual([t.outcome for t in result.trials], [Outcome.PASS, Outcome.PASS, Outcome.FAIL, Outcome.PASS])

    def test_stable_interaction_and_group_cache(self):
        calls = Counter()
        def oracle(changes):
            calls[changes] += 1
            return (Outcome.FAIL if len(changes) == 2 else Outcome.PASS), 'test'
        result = isolate(self.changes, oracle, repeats=3)
        self.assertEqual(result.status, 'FOUND')
        self.assertEqual(result.changes, self.changes)
        self.assertEqual(len(result.trials), 12)
        self.assertTrue(all(n == 3 for n in calls.values()))

    def test_unknown_repeat_prevents_minimality(self):
        calls = Counter()
        def oracle(changes):
            calls[changes] += 1
            if len(changes) == 2:
                return Outcome.FAIL, 'regression'
            if changes and calls[changes] == 2:
                return Outcome.UNKNOWN, 'timeout'
            return Outcome.PASS, 'baseline'
        result = isolate(self.changes, oracle, repeats=2)
        self.assertEqual(result.status, 'PARTIAL')
        self.assertEqual(set(result.unknown_removals), {'a', 'b'})
        self.assertEqual(result.budget_skipped_removals, ())

    def test_budget_never_starts_incomplete_group(self):
        for budget in range(2, 13):
            with self.subTest(budget=budget):
                result = isolate(self.changes, lambda c: (Outcome.FAIL if len(c) == 2 else Outcome.PASS, 'test'), budget, repeats=3)
                self.assertLessEqual(len(result.trials), budget)
                self.assertEqual(len(result.trials) % 3, 0)
                if 6 <= budget < 12:
                    self.assertEqual(result.status, 'PARTIAL')
                    self.assertTrue(result.budget_skipped_removals)
                if budget < 12:
                    self.assertFalse(result.one_minimal)

    def test_validation(self):
        for invalid in (0, -1, 1.5, True):
            with self.assertRaisesRegex(ValueError, 'repeats'):
                isolate(self.changes, lambda c: (Outcome.PASS, 'test'), repeats=invalid)

    def test_cli_reports_real_attempts_aggregates_and_no_flaky_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good, bad, target = root / 'good.txt', root / 'bad.txt', root / 'candidate.txt'
            good.write_text('a==1\n')
            bad.write_text('a==2\n')
            output, error = io.StringIO(), io.StringIO()
            calls = Counter()
            def oracle(changes):
                calls[changes] += 1
                return (Outcome.FAIL if changes and calls[changes] % 2 else Outcome.PASS), 'test'
            with patch('depbisect.__main__.Runner', return_value=oracle), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main(['bisect', str(good), str(bad), '--project', directory,
                             '--wheelhouse', directory, '--execute', '--json', '--progress',
                             '--budget', '5', '--repeats', '2', '--write-candidate', str(target), '--test', 'python'])
            self.assertEqual(code, 2)
            self.assertFalse(target.exists())
            report = json.loads(output.getvalue())
            self.assertEqual(report['summary']['probes'], 4)
            self.assertEqual(report['summary']['remaining_budget'], 1)
            self.assertEqual(report['candidate_export']['status'], 'NOT_WRITTEN')
            self.assertEqual([g['outcome'] for g in report['repeated_candidates']], ['PASS', 'UNKNOWN'])
            self.assertEqual([g['trial_indices'] for g in report['repeated_candidates']], [[0, 1], [2, 3]])
            self.assertEqual(len(error.getvalue().splitlines()), 8)
