#!/usr/bin/env python3
"""Run the code component's unittest suite and write a component-result/v1 report."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run(start, pattern, stream=sys.stderr):
    """Discover and run tests under ROOT/start; return the structured report."""
    directory = (ROOT / start).resolve()
    if not directory.is_relative_to(ROOT) or not directory.is_dir():
        raise ValueError("Test directory must exist inside code/: " + start)
    sys.path.insert(0, str(ROOT))  # tests can import project modules relative to code/
    suite = unittest.defaultTestLoader.discover(str(directory), pattern=pattern)
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    problems = ([{"id": t.id(), "outcome": "failed"} for t, _ in result.failures]
                + [{"id": t.id(), "outcome": "error"} for t, _ in result.errors]
                + [{"id": t.id(), "outcome": "unexpected_success"} for t in result.unexpectedSuccesses])
    skipped = len(result.skipped)
    failed = len(problems)
    passed = result.testsRun - skipped - failed
    outcome = "violated" if failed else "pass" if passed else "unknown"
    return {"schema": "component-result/v1", "kind": "tests", "outcome": outcome,
            "tests": {"passed": passed, "failed": failed, "skipped": skipped},
            "problems": problems, "framework": "unittest",
            "discovery": {"start": start, "pattern": pattern},
            "runtime": {"python": platform.python_version(), "implementation": platform.python_implementation()},
            "completed_at": datetime.now(timezone.utc).isoformat()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="tests", help="Test directory relative to code/")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--output", type=Path, required=True,
                        help="New result file; existing evidence is never overwritten")
    args = parser.parse_args(argv)
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("Output already exists; choose a new evidence path")
        result = run(args.start, args.pattern)
        result["command"] = ["python3", "scripts/run_tests.py", *(argv if argv is not None else sys.argv[1:])]
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
        print(f"{result['outcome']}: {result['tests']}; {args.output}")
    except (OSError, ValueError) as exc:
        print("Test runner failed: " + str(exc), file=sys.stderr)
        return 2
    return 0 if result["outcome"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
