import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
from collections import Counter
from . import __version__
from .core import diff, isolate
from .lockfiles import read_snapshot, validate_pair
from .runner import Runner

def _next_step(status):
    return {
        "FOUND": "Confirm the candidate change set in the original project, then pin or report the affected versions.",
        "PARTIAL": "Increase the probe budget or timeout, and resolve unknown installations before rerunning.",
        "BASELINE_NOT_PASSING": "Verify the known-good snapshot, wheel availability and test command before bisecting.",
        "REGRESSION_NOT_REPRODUCED": "Verify that the bad snapshot fails with the same test command; inspect unknown outcomes.",
        "NO_CHANGES": "The package pins are identical; compare other changes such as Python, code or configuration.",
    }[status]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Isolate dependency regressions with reproducible tests.")
    parser.add_argument("--version", action="version", version=f"DepBisect {__version__}")
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("diff", "bisect"):
        p = sub.add_parser(name)
        p.add_argument("good", type=Path, help="known-good flat pins or .lock (uv) snapshot")
        p.add_argument("bad", type=Path, help="known-bad flat pins or .lock (uv) snapshot")
        p.add_argument("--json", action="store_true")
        if name == "bisect":
            p.add_argument("--project", type=Path, required=True)
            p.add_argument("--wheelhouse", type=Path)
            p.add_argument("--allow-index", action="store_true")
            p.add_argument("--execute", action="store_true", help="explicitly authorize trusted code execution")
            p.add_argument("--budget", type=int, default=64)
            p.add_argument("--timeout", type=float, default=120)
            p.add_argument("--test", nargs="+", required=True,
                           help="test executable and arguments; 0=pass, 1=fail, other=unknown; use -- before dash-prefixed test args")
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if "--" in argv:
        split = argv.index("--")
        extra = argv[split+1:]
        argv = argv[:split]
    args = parser.parse_args(argv)
    try:
        good_snapshot = read_snapshot(args.good)
        bad_snapshot = read_snapshot(args.bad)
        validate_pair(good_snapshot, bad_snapshot, executing=args.mode == "bisect")
        good, bad = good_snapshot.pins, bad_snapshot.pins
        changes = diff(good, bad)
        if args.mode == "diff":
            if extra:
                parser.error("unexpected test arguments")
            if args.json:
                print(json.dumps([asdict(c) for c in changes], indent=2))
            else:
                print(f"Snapshots: {good_snapshot.format} ({len(good)} packages) -> {bad_snapshot.format} ({len(bad)} packages)")
                print("\n".join(map(str, changes)) or "No dependency changes")
            return 0
        if not args.execute:
            parser.error("bisect executes trusted code; pass --execute only after reviewing it")
        if not args.allow_index and args.wheelhouse is None:
            parser.error("provide --wheelhouse (offline) or explicitly opt into --allow-index")
        if args.wheelhouse and not args.wheelhouse.is_dir():
            parser.error("--wheelhouse must be a directory")
        if not args.project.is_dir() or args.project.resolve() == Path(args.project.anchor or "/"):
            parser.error("--project must be a dedicated project directory")
        if args.budget < 2 or args.timeout <= 0:
            parser.error("budget must be >= 2 and timeout > 0")
        runner = Runner(good, args.project, args.wheelhouse, args.test + extra,
                        args.timeout, args.allow_index)
        result = isolate(changes, runner, args.budget)
        report = asdict(result)
        report["inputs"] = {
            "good_sha256": hashlib.sha256(args.good.read_bytes()).hexdigest(),
            "bad_sha256": hashlib.sha256(args.bad.read_bytes()).hexdigest(),
            "good_snapshot": good_snapshot.metadata(),
            "bad_snapshot": bad_snapshot.metadata(),
        }
        counts = Counter(trial.outcome.value for trial in result.trials)
        report["summary"] = {
            "candidate_changes": len(changes),
            "budget": args.budget,
            "probes": len(result.trials),
            "outcomes": {outcome: counts[outcome] for outcome in ("PASS", "FAIL", "UNKNOWN")},
            "unknown_reasons": dict(Counter(
                trial.reason for trial in result.trials if trial.outcome.value == "UNKNOWN"
            )),
        }
        report["next_step"] = _next_step(result.status)
        if good_snapshot.format == "uv":
            report["reproducibility_note"] = (
                "The uv locks are projected to package name/version pins, not uv sync or hash-verified installs."
            )
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(f"Status: {result.status} | probes: {len(result.trials)} | verified 1-minimal: {result.one_minimal}")
            print(
                "Outcomes: " + ", ".join(f"{outcome}={count}" for outcome, count in report["summary"]["outcomes"].items())
            )
            for change in result.changes:
                print(f"  {change}")
            for trial in result.trials:
                print(f"  {trial.outcome.value:7} [{', '.join(c.name for c in trial.changes) or 'baseline'}] {trial.reason}")
            print(f"Next: {report['next_step']}")
            if "reproducibility_note" in report:
                print(report["reproducibility_note"])
        return 0 if result.status == "FOUND" else 2
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
if __name__ == "__main__":
    raise SystemExit(main())
