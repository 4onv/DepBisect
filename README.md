# DepBisect

**Find which dependency updates actually broke your tests.**

A grouped dependency update changes six packages. The test breaks, but each
upgrade passes on its own. Which combination caused the regression?

DepBisect compares two pinned dependency snapshots, installs candidate subsets
in fresh virtual environments, and uses your real test command as the oracle.
It searches for a failing subset, including interactions, rather than guessing
from package release notes.

## Quick start (offline demo)

Python 3.10+ with pip/venv is required for flat snapshots. Native uv.lock parsing
requires Python 3.11+. DepBisect itself has no external runtime dependencies.

```bash
python demo/make_wheels.py
python -m depbisect diff demo/good.txt demo/bad.txt
python -m depbisect bisect demo/good.txt demo/bad.txt --project demo/project --wheelhouse demo/wheelhouse --execute --test python test_regression.py
```

The demo creates six tiny packages with two versions each. Only alpha and
beta together cause a failing test. The other four can be excluded.

## Real project

Supply two complete, platform-specific snapshots in exact `name==version`
format. Comments are supported; ranges, URL installs, markers, extras,
recursive includes and hashes are rejected in flat snapshots. Export pinned
dependencies for the same Python version and OS from your two environments
(or use the native uv.lock subset below). A snapshot is the
full dependency closure, excluding the separately provided test tooling
bootstrap; incomplete pins may produce UNKNOWN.

```bash
python -m depbisect diff good.txt bad.txt
python -m depbisect bisect good.txt bad.txt --project ./my-test-project --wheelhouse ./trusted-wheels --execute --test python -- -m pytest -q
```

Include pytest itself in your snapshots if needed. The tested command receives
exit code semantics: **0 pass, 1 regression, anything else unknown**. Adapt
test commands to that convention. Avoid commands that return 1 for setup
errors unrelated to the regression.

You can opt into network-backed package installation with `--allow-index`;
default installation is offline and only prebuilt wheels are accepted.
`--json` emits trials, result, source snapshot SHA-256 hashes, package counts,
PASS/FAIL/UNKNOWN totals, grouped unknown reasons and an actionable next step. Set
`--budget` for maximum candidate count (default 64) and `--timeout` per
subprocess (default 120 seconds).

## Native uv.lock support (v0.2)

For a supported uv lock, name it `uv.lock` or another filename ending in `.lock`.
No conversion is needed.

```bash
python -m depbisect diff tests/fixtures/good.uv.lock tests/fixtures/bad.uv.lock
python -m depbisect bisect old.uv.lock new.uv.lock --project ./my-test-project --wheelhouse ./trusted-wheels --execute --test python -- -m pytest -q
```

The parser accepts uv lock version 1, revisions 0–5, for a **single virtual root
project** using the public PyPI registry. It requires a complete reachable
dependency graph, one exact version per package, universal Python wheels
(`py3-none-any` or `py2.py3-none-any`), and a simple Python lower bound
(`>=3.11`, optionally with an upper bound, e.g. `>=3.11,<3.14`).
The virtual root is excluded from the package pins. The project directory is
copied for testing rather than installed automatically.

**Deliberate limits:** platform-specific/native wheels, environment or resolution
markers, extras, dependency groups, editable/workspace packages, alternative
indexes, git/local/URL sources, and unknown lock features are rejected instead
of guessed. Export a flat platform-specific dependency closure in these cases.
Use the same project and Python range for both locks; mixed formats can be
compared with `diff` but cannot be executed by `bisect`. Running Python must
satisfy the lock range.

This is a **name/version projection**, not `uv sync`: uv artifact hashes, source
URLs, and wheel selection are not enforced during installation. Use a trusted
wheelhouse containing the expected artifacts. The lock parser never downloads
or executes its URLs. An installer error or incompatible combination is UNKNOWN,
not evidence that a package caused a regression.

### Reproduce a real-package behavior change

The checked-in fixtures are uv 0.13.15 lockfiles generated from public PyPI
metadata for certifi 2025.8.3 and idna 3.10 / 3.11. This example demonstrates a
version-specific exception contract on Python 3.12, **not an upstream bug claim**.
Download the public wheel artifacts first, then run the bisect entirely offline:

```bash
python -m pip download --only-binary=:all: --no-deps -d wheelhouse certifi==2025.8.3 idna==3.10
python -m pip download --only-binary=:all: --no-deps -d wheelhouse idna==3.11
python -m depbisect bisect tests/fixtures/good.uv.lock tests/fixtures/bad.uv.lock --project demo/uv-project --wheelhouse wheelhouse --execute --test python test_contract.py
```

This should isolate the idna change on Python 3.12. Unicode version behavior
can differ on other interpreters. The offline synthetic demo remains the
portable deterministic smoke test.

## What the result means

- FOUND: observed a failing subset and every one-change removal passed;
  **1-minimal under this test oracle**, not globally minimal or proof of blame.
- PARTIAL: a smaller failing set may exist; budget or unknown outcomes prevented
  verifying 1-minimality. No unknown result is treated as passing.
- BASELINE_NOT_PASSING / REGRESSION_NOT_REPRODUCED / NO_CHANGES: the boundary
  conditions for reliable isolation were not met.

Exit 0 means FOUND (or successful diff); exit 2 means other bisect statuses
or usage error. Installation failures, dependency conflicts, subprocess
timeouts and other test exit codes are UNKNOWN.

## Safety

Only run **trusted test code and wheels**. This CLI requires `--execute`
and never invokes a shell implicitly. Each candidate gets a fresh venv,
temporary copied project (common private/build files and symlinks excluded),
temporary home directory, minimized subprocess environment and no implicit
pip index access. It does not modify the original checkout or write to GitHub.
These controls are **not a security sandbox**: code could still access your
host/network. Use a dedicated container or disposable VM for untrusted
packages; do not rely on the filename exclusions to sanitize a project.
Raw subprocess output is deliberately not saved or printed. Timeouts
apply per subprocess, not to total runtime or arbitrary descendants;
run trust-bound workloads.

## Development

```bash
python -m unittest discover -s tests -v
```

Next steps include environment-aware lock resolution, stronger artifact hash
verification, repeat/flakiness detection, resumable caches and container execution.
