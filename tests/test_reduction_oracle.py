import unittest
from itertools import combinations, product

from depbisect.core import Change, Outcome, isolate

CHANGES = tuple(Change(name, "1", "2") for name in "abc")
SUBSETS = [
    subset for n in range(len(CHANGES) + 1) for subset in combinations(CHANGES, n)
]


class ReductionOracleTests(unittest.TestCase):
    def test_all_three_package_outcomes(self):
        for outcomes in product(Outcome, repeat=len(SUBSETS)):
            oracle = {subset: (outcome,) for subset, outcome in zip(SUBSETS, outcomes)}
            for budget in range(2, len(SUBSETS) + 1):
                with self.subTest(outcomes=outcomes, budget=budget):
                    self.check_reduction(oracle, budget, repeats=1)

    def test_repeat_pairs(self):
        # Vary one group at a time, including the baseline and full candidate.
        for subset in SUBSETS:
            for pair in product(Outcome, repeat=2):
                oracle = dict.fromkeys(SUBSETS, (Outcome.PASS,) * 2)
                oracle[CHANGES] = (Outcome.FAIL,) * 2
                oracle[subset] = pair
                for budget in range(2, 2 * len(SUBSETS) + 1):
                    with self.subTest(subset=subset, pair=pair, budget=budget):
                        self.check_reduction(oracle, budget, repeats=2)

    def check_reduction(self, oracle, budget, repeats):
        calls = []
        observed = {}

        def probe(candidate):
            group = observed.setdefault(candidate, [])
            self.assertLess(len(group), repeats, candidate)
            outcome = oracle[candidate][len(group)]
            group.append(outcome)
            calls.append((candidate, outcome))
            return outcome, "oracle"

        result = isolate(CHANGES, probe, budget, repeats=repeats)
        self.assertLessEqual(len(calls), budget)
        self.assertEqual([(t.changes, t.outcome) for t in result.trials], calls)
        for group in observed.values():
            self.assertEqual(len(group), repeats)

        passed = [Outcome.PASS] * repeats
        failed = [Outcome.FAIL] * repeats
        self.assertIn((), observed)
        if (
            observed[()] != passed
            or budget < 2 * repeats
            or observed[CHANGES] != failed
        ):
            self.assertNotIn(result.status, ("FOUND", "PARTIAL"))
            self.assertFalse(result.one_minimal)
            return

        # Check the evidence for the returned subset, independent of search order.
        self.assertEqual(observed[result.changes], failed)
        unknown, skipped = [], []
        for removed in result.changes:
            remaining = tuple(c for c in result.changes if c != removed)
            if remaining not in observed:
                self.assertLess(budget - len(calls), repeats)
                skipped.append(removed.name)
            elif observed[remaining] != passed:
                self.assertNotEqual(observed[remaining], failed)
                unknown.append(removed.name)
        self.assertEqual(result.unknown_removals, tuple(unknown))
        self.assertEqual(result.budget_skipped_removals, tuple(skipped))
        self.assertEqual(result.status, "PARTIAL" if unknown or skipped else "FOUND")
        self.assertEqual(result.one_minimal, not unknown and not skipped)
