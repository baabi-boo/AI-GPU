# SPDX-License-Identifier: Apache-2.0
"""Plan, execute or audit a paired local ranking experiment."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .. import rankbench, rankplan
from ..checkpoint import Vault
from ..rankbench.input import decode, read
from . import Protocol, Restart, audit, plan


def _arguments(values):
    parser = argparse.ArgumentParser(prog="python3 -m aigpu_ccl.rankcheck", allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for name, help_text in (("plan", "preflight placements and bounds"),
                            ("run", "execute and compare local placements")):
        command = commands.add_parser(name, help=help_text, allow_abbrev=False)
        command.add_argument("study", type=Path, help="rankbench JSON recipe")
        command.add_argument("sessions", type=Path, help="one sequence of IDs per line")
        if name == "run":
            command.add_argument("output", type=Path, help="new archive directory")
        command.add_argument("--policy", type=Path, help="rankplan policy JSON")
        command.add_argument("--protocol", type=Path, help="pair settings and limits JSON")
        command.add_argument("--source", type=Path, help="existing rankbench vault")
        command.add_argument("--updates", type=int, help="completed updates in source")
        command.add_argument("--generation", type=int, help="current catalog generation")
        command.add_argument("--revision", type=int, help="retained source revision, defaults to tip")
        command.add_argument("--state", help="previous state observation")
        command.add_argument("--answers", help="previous validation observation")
    inspect = commands.add_parser("audit", help="validate an existing archive", allow_abbrev=False)
    inspect.add_argument("directory", type=Path, help="completed private experiment directory")
    inspect.add_argument("sessions", type=Path, help="original text sequences")
    inspect.add_argument("--expected", help="expected SHA-256 of canonical summary.json")
    args = parser.parse_args(values)
    if args.action != "audit":
        if args.source is None:
            if any(item is not None for item in (
                args.updates, args.generation, args.revision, args.state, args.answers
            )):
                parser.error("restore cursor options require --source")
        elif args.updates is None or args.generation is None:
            parser.error("--source requires both --updates and --generation")
        if (args.state is None) != (args.answers is None):
            parser.error("provide --state and --answers together")
    return args


def _prepare(args):
    study = rankbench.load(args.study)
    corpus = rankbench.sessions(study, args.sessions)
    policy = rankplan.Policy() if args.policy is None else rankplan.load(args.policy)
    protocol = Protocol()
    if args.protocol is not None:
        protocol = Protocol(**decode(read(args.protocol, 64 << 10)))
    start = None
    if args.source is not None:
        revision = args.revision if args.revision is not None else 0
        point = Vault(args.source).snapshot(revision, generation=args.generation)
        observed = None
        if args.state is not None:
            observed = rankbench.Boundary(args.state, args.answers)
        start = Restart(point, args.updates, observed)
    return plan(study, corpus, policy=policy, protocol=protocol, start=start), start


def main(values=None):
    args = _arguments(values)
    try:
        if args.action == "audit":
            report = audit(args.directory, args.sessions, expected=args.expected)
        else:
            prepared, start = _prepare(args)
            if args.action == "plan":
                print(prepared.json(), flush=True)
                return 0
            report = prepared.execute(args.output, start=start)
        print(report.json(), flush=True)
        return 0 if report.passed else 3
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, OverflowError, ImportError) as error:
        print(f"rankcheck: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
