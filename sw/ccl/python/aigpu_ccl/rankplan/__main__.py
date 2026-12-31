# SPDX-License-Identifier: Apache-2.0
"""Produce a runnable experiment or full placement diagnostics on stdout."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .. import rankbench
from . import advice, policy


def main(values=None):
    parser = argparse.ArgumentParser(prog="python3 -m aigpu_ccl.rankplan", allow_abbrev=False)
    parser.add_argument("study", type=Path, help="rankbench JSON settings")
    parser.add_argument("sessions", type=Path, help="chronological item IDs, one sequence per line")
    parser.add_argument("--policy", type=Path, help="placement limits, capacities and prices")
    parser.add_argument("--updates", type=int, default=0, help="initial completed updates")
    parser.add_argument("--recipe", action="store_true", help="emit only the proposed rankbench study")
    args = parser.parse_args(values)
    try:
        configuration = policy.Policy() if args.policy is None else policy.load(args.policy)
        study = rankbench.load(args.study)
        corpus = rankbench.sessions(study, args.sessions)
        result = advice.plan(study, corpus, policy=configuration, updates=args.updates)
        print(rankbench.serialize(result.proposed) if args.recipe else result.json(), flush=True)
    except (OSError, RuntimeError, TypeError, ValueError, OverflowError, ImportError) as error:
        print(f"rankplan: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
