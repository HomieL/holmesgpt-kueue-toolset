#!/usr/bin/env python3
"""Set up or tear down one of the failure scenarios in evals/ on the current cluster.

Each scenario's test_case.yaml carries the `before_test` / `after_test` shell
scripts HolmesGPT's eval runner uses. This runs the same scripts by hand, so a
scenario can be reproduced on any cluster (kind is enough) and investigated with
`holmes ask`.

Usage:
    python scripts/scenario.py list
    python scripts/scenario.py up 290
    python scripts/scenario.py down 290
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

EVALS_DIR = Path(__file__).resolve().parent.parent / "evals"


def find_scenario(key: str) -> Path:
    matches = [p for p in EVALS_DIR.iterdir() if p.is_dir() and (p.name == key or p.name.startswith(f"{key}_"))]
    if len(matches) != 1:
        raise SystemExit(f"no single scenario matches {key!r}; run `scenario.py list`")
    return matches[0]


def load_test_case(scenario: Path) -> dict:
    return yaml.safe_load((scenario / "test_case.yaml").read_text(encoding="utf-8"))


def cmd_list(_: argparse.Namespace) -> int:
    for scenario in sorted(p for p in EVALS_DIR.iterdir() if p.is_dir()):
        print(f"{scenario.name}\n    {load_test_case(scenario)['user_prompt']}\n")
    return 0


def run_hook(scenario: Path, hook: str) -> int:
    bash = shutil.which("bash")
    if not bash:
        raise SystemExit("bash is required")
    script = load_test_case(scenario)[hook]
    print(f"==> {hook} for {scenario.name}", flush=True)
    # Plain `bash -c`, as the eval runner does: the hooks handle their own errors.
    return subprocess.run([bash, "-c", script], cwd=scenario).returncode


def cmd_up(args: argparse.Namespace) -> int:
    scenario = find_scenario(args.scenario)
    code = run_hook(scenario, "before_test")
    if code == 0:
        print(f"\nScenario ready. Ask Holmes:\n\n  holmes ask -t toolset/kueue.yaml \"{load_test_case(scenario)['user_prompt']}\"\n")
    return code


def cmd_down(args: argparse.Namespace) -> int:
    return run_hook(find_scenario(args.scenario), "after_test")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list scenarios").set_defaults(func=cmd_list)
    for name, func in (("up", cmd_up), ("down", cmd_down)):
        p = sub.add_parser(name, help=f"run the scenario's {'before' if name == 'up' else 'after'}_test")
        p.add_argument("scenario", help="scenario number or directory name, e.g. 290")
        p.set_defaults(func=func)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
