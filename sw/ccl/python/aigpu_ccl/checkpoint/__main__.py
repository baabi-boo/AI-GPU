# SPDX-License-Identifier: Apache-2.0
"""Inspect, branch or compare local sharded checkpoints without starting a collective."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import sys

from ..managed import Budget, Placement
from .catalog import Retention
from .collective import Vault
from .diagnostics import _identity
from .numerics import Rules, Tolerance


def _source(parser, *, other=False):
    prefix = "--other-" if other else "--"
    parser.add_argument("other" if other else "source", type=Path, help="existing vault")
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument(prefix + "revision", type=int, default=0, help="revision number, zero for tip")
    selector.add_argument(prefix + "label", help="retained revision label")
    parser.add_argument(prefix + "generation", type=int, help="expected catalog generation")


def _threshold(text):
    value = float(text)
    # Preserve the Python API's rejection of nonzero tolerances
    # rounded away when converting to binary64.
    if not value:
        try:
            if Decimal(text):
                raise argparse.ArgumentTypeError("threshold underflows binary64")
        except InvalidOperation as exc:
            raise argparse.ArgumentTypeError("invalid decimal threshold") from exc
    return value


def arguments(values):
    parser = argparse.ArgumentParser(prog="python3 -m aigpu_ccl.checkpoint", allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    verify = commands.add_parser("verify", help="decode and check one revision", allow_abbrev=False)
    _source(verify)
    for name, about in (("plan", "inspect storage costs of a branch"),
                        ("branch", "copy and verify an independent history")):
        item = commands.add_parser(name, help=about, allow_abbrev=False)
        _source(item)
        if name == "branch":
            item.add_argument("target", type=Path, help="new vault directory")
        item.add_argument("--history", type=int, default=1, help="revisions ending at selected tip")
        item.add_argument("--retain", type=int, help="target revision limit, defaults to source policy")
        item.add_argument("--bytes", type=int, help="target retained bytes, defaults to source policy")
    diff = commands.add_parser("compare", help="check logical values against source", allow_abbrev=False)
    _source(diff)
    _source(diff, other=True)
    diff.add_argument("--owners", type=int, help="comparison partitions along the first axis")
    diff.add_argument("--arrays", type=int, default=Budget().arrays, help="host array budget in bytes")
    diff.add_argument("--samples", type=int, default=4, help="failure examples per field")
    diff.add_argument("--numeric", action="store_true", help="enable numerical floating-point checks")
    diff.add_argument("--absolute", type=_threshold, help="absolute tolerance")
    diff.add_argument("--relative", type=_threshold, help="relative tolerance against source")
    diff.add_argument("--ulps", type=int, help="ULP tolerance")
    diff.add_argument("--equal-nan", action="store_true", help="accept pairs of NaNs")
    diff.add_argument("--signed-zero", action="store_true", help="fail on zero sign changes")
    diff.add_argument("--exact", action="append", help="field requiring all bits even in numerical mode")
    args = parser.parse_args(values)
    if args.action == "compare" and not args.numeric:
        if (args.absolute is not None or args.relative is not None or args.ulps is not None
                or args.signed_zero or args.equal_nan or args.exact):
            parser.error("floating point options require --numeric")
    return args


def _report(snapshot):
    verified = snapshot.verify()
    return {
        "snapshot": _identity(snapshot.entry), "generation": snapshot.generation,
        "files": verified.files, "frames": verified.frames, "compressed": verified.compressed,
        "vault": snapshot.vault.identity.hex(),
    }


def _branch(args, source):
    source_policy = source.vault.catalog().policy
    target = Retention(source_policy.entries if args.retain is None else args.retain,
                       source_policy.bytes if args.bytes is None else args.bytes)
    plan = source.select(history=args.history, policy=target)
    result = {
        "source": source.vault.identity.hex(), "source_generation": source.generation,
        "generation": plan.tip.generation, "policy": asdict(plan.policy),
        "revisions": [_identity(entry) for entry in plan.entries], "files": plan.files,
        "bytes": plan.bytes, "logical": plan.logical, "headroom": plan.headroom,
    }
    if args.action == "branch":
        branch = source.branch(args.target, history=args.history, policy=target)
        result.update(vault=branch.vault.identity.hex(), frames=branch.frames, compressed=branch.compressed)
    return result


def _rules(args):
    if not args.numeric:
        return Rules(samples=args.samples)
    tolerance = Tolerance(args.absolute or 0.0, args.relative or 0.0, args.ulps or 0,
                          args.equal_nan, args.signed_zero)
    exact = dict.fromkeys(args.exact) if args.exact else None
    if args.exact and len(exact) != len(args.exact):
        raise ValueError("repeated field in --exact")
    return Rules(tolerance, fields=exact, samples=args.samples)


def _compare(args, source):
    second = args.other_label if args.other_label is not None else args.other_revision
    other = Vault(args.other).snapshot(second, generation=args.other_generation)
    placement = None
    if args.owners is not None:
        placement = Placement.partition(source.inspect().schema.storage.schema, args.owners)
    report = source.compare(other, rules=_rules(args), placement=placement,
                            budget=Budget(arrays=args.arrays))
    result = report.as_dict()
    result.update(source=source.vault.identity.hex(), source_generation=source.generation,
                  other=other.vault.identity.hex(), other_generation=other.generation)
    return result


def execute(args):
    revision = args.label if args.label is not None else args.revision
    source = Vault(args.source).snapshot(revision, generation=args.generation)
    if args.action == "verify":
        return _report(source)
    if args.action == "compare":
        return _compare(args, source)
    return _branch(args, source)


def main(values=None):
    args = arguments(values)
    try:
        result = execute(args)
        print(json.dumps(result, allow_nan=False, separators=(",", ":"), sort_keys=True), flush=True)
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, OverflowError) as error:
        print(f"checkpoint: {error}", file=sys.stderr)
        return 1
    return 0 if result.get("passed", True) else 3


if __name__ == "__main__":
    raise SystemExit(main())
