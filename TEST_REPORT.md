# Verified local test report — v0.2.0

Environment: Python 3.12.16, Linux x86-64; uv 0.13.15 generated the two real
lockfile fixtures. All test probes installed from local wheels without network.

- Unit and CLI regression suite: 16 tests, all passed.
- Genuine uv fixture JSON diff: idna 3.10 to 3.11; certifi unchanged.
- The three downloaded public PyPI wheels matched the SHA-256 hashes in the
  fixtures in an independent validation. The tool itself does not enforce these
  hashes during install.
- Installed package wheel: console entrypoint `depbisect --version` returned
  0.2.0; fixture JSON diff returned the expected idna change.
- Real dependency demonstration: a Python 3.12 compatibility contract that
  expects `InvalidCodepoint` on a newly classified Unicode character passed
  with idna 3.10 and failed with 3.11. Isolated in two probes; verified
  1-minimal. This is an illustrative contract, not a claim that idna is buggy.
- Original synthetic demo preserved: six changes, alpha/beta interaction
  isolated in eight probes, with five passes, three failures and zero unknowns.

Representative output:

```
Status: FOUND | probes: 8 | verified 1-minimal: True
Outcomes: PASS=5, FAIL=3, UNKNOWN=0
  dbdemo-alpha: 1.0 -> 2.0
  dbdemo-beta: 1.0 -> 2.0
```

The first GitHub CI run identified a clean-checkout test fixture problem: the
mocked runner expected the generated demo wheel directory before CI generated it.
The test now creates its own temporary wheelhouse, and CI matrix failures no longer
cancel sibling jobs. The updated clean-source test suite passes locally. Remote CI
results for the correction are not yet claimed.
Windows/macOS and newer uv lock revisions are not verified.

## v0.3.0 candidate export verification

Python 3.12.16 on Linux x86-64; 23 unit/CLI regression tests passed.
The offline demo executed eight real fresh-venv probes: five PASS, three FAIL,
zero UNKNOWN. It returned FOUND (verified 1-minimal), exporting six sorted pins
with alpha and beta at 2.0, all four other packages at 1.0. The standard diff
command confirmed exactly those two upgrades. An additional independent
fresh-venv replay of the exported snapshot returned FAIL (test exit 1).
Boundary and unknown outcomes, partial results, uv projection, no-overwrite
behavior and concurrent target creation are covered by unit tests. Python 3.10
and remote CI were not run for v0.3.0 locally; the uv-specific test is skipped
when tomllib is unavailable. No source distribution or PyPI publication was made.

## v0.5.0 release candidate verification

Python 3.12 on Linux x86-64: 65 unit/CLI regression tests passed.
The existing six-change synthetic fixture ran with `--repeats 2 --budget 32`
in a network-isolated environment: 16 fresh-venv executions (10 PASS, 6 FAIL,
0 UNKNOWN), eight candidate groups, verified 1-minimal FOUND for alpha/beta.
Mixed results, UNKNOWN results, incomplete group budgets, cache reuse, JSON
attempt group indices, invalid repeat counts, and no flaky candidate export
are covered. Virtual-root metadata matching/mismatch, missing metadata, and
compatible repeated non-root metadata are also covered. Windows/macOS and
remote CI for this candidate were not run locally.
