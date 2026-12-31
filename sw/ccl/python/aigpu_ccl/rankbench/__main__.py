# SPDX-License-Identifier: Apache-2.0
"""Run bounded ranking experiments with private local workers."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from ..checkpoint import Retention, Vault
from .continuity import Boundary
from .input import encode, load, sessions
from .planning import plan
from .run import resume, run, status


def arguments(values):
    parser = argparse.ArgumentParser(prog="python3 -m aigpu_ccl.rankbench", allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for mode, description in (("plan", "calculate deterministic costs without execution"),
                              ("run", "start a new training experiment"),
                              ("resume", "continue training or verify a specific checkpoint")):
        item = commands.add_parser(mode, help=description, allow_abbrev=False)
        item.add_argument("config", type=Path, help="JSON study")
        item.add_argument("sessions", type=Path, help="one sequence of item IDs per line")
        if mode == "plan":
            item.add_argument("--updates", type=int, default=0, help="initial update cursor")
            continue
        item.add_argument("vault", type=Path, help="private checkpoint directory")
        item.add_argument("--epoch", type=int, default=1, help="first private session epoch")
        if mode == "run":
            item.add_argument("--retain", type=int, default=Retention().entries, help="revision limit")
            item.add_argument("--bytes", type=int, default=Retention().bytes, help="retained bytes")
        else:
            item.add_argument("--updates", type=int, required=True, help="completed updates at the tip")
            item.add_argument("--generation", type=int, required=True, help="observed catalog generation")
            item.add_argument("--state", help="expected state from a previously measured boundary")
            item.add_argument("--answers", help="expected validation answers from the same boundary")
    inspect = commands.add_parser("inspect", help="read the checkpoint catalog", allow_abbrev=False)
    inspect.add_argument("vault", type=Path)
    inspect.add_argument("--audit", action="store_true", help="also verify every retained file")
    args = parser.parse_args(values)
    if args.action == "resume" and (args.state is None) != (args.answers is None):
        parser.error("--state and --answers must be provided together")
    return args


def execute(args):
    if args.action == "inspect":
        return encode(status(Vault(args.vault), audit=args.audit))
    study = load(args.config)
    corpus = sessions(study, args.sessions)
    if args.action == "plan":
        return encode(plan(study, corpus, updates=args.updates).as_dict())
    if args.action == "run":
        retention = Retention(args.retain, args.bytes)
        return run(study, corpus, args.vault, retention=retention, epoch=args.epoch).json()
    boundary = None if args.state is None else Boundary(args.state, args.answers)
    return resume(study, corpus, Vault(args.vault), updates=args.updates, generation=args.generation,
                  boundary=boundary, epoch=args.epoch).json()


def main(arguments_list=None):
    args = arguments(arguments_list)
    try:
        print(execute(args), flush=True)
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError, ImportError) as error:
        print(f"rankbench: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
