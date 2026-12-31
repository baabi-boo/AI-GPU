# SPDX-License-Identifier: Apache-2.0
"""Manage explicit KV checkpoints, inspect row probabilities and qualify streaming graph inputs."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .. import rv64
from ..bundle import publish_new, read_file
from ..cli import _Once, _print
from ..ir import InvalidIR, dumps
from ..training.data import signature
from .checkpoint import load, save
from .chunk import Chunk
from .config import MAX_SPEC, Spec
from .oracle import trace
from .plan import Plan
from .prefill import Prefill, transfer
from .verify import DEFAULT_TOLERANCE, check


def _spec(path):
    return Spec.loads(read_file(path, limit=MAX_SPEC))


def _source(args):
    plan = Plan(_spec(args.spec))
    if args.command == "graph":
        publish_new(args.output, dumps(plan.graph))
        _print(plan.describe())
    else:
        initial = plan.empty(position=args.position)
        _print({"snapshot_sha256": save(initial, args.output), "cache": initial.describe()})


def _checkpoint(args):
    return load(args.cache, expected_sha256=args.sha256)


def _state(args):
    state = _checkpoint(args)
    if args.command == "status":
        _print({"state_sha256": state.digest, "spec": state.spec.describe(), **state.describe()})
        return
    if args.command == "transfer":
        new = transfer(state, _spec(args.spec))
    elif args.command == "fork":
        parents = tuple(None if name == "new" else int(name) for name in args.parent)
        new = state.remap(parents)
    else:
        new = state.rewind(args.remove)
    _print({"snapshot_sha256": save(new, args.output), "cache": new.describe()})


def _invoke(args):
    from ..frontend import read_checkpoint, write_checkpoint

    state = _checkpoint(args)
    plan = Plan(state.spec)
    if args.command == "prefill":
        prompt = Prefill.read(plan, state, args.features, args.active)
        response = prompt.stream.verify(tolerance=rv64.Tolerance(args.rtol, args.atol))
        context, final = prompt.assemble(response), response.final
        record = {"prompt": prompt.describe(), **response.describe()}
    else:
        raw = read_checkpoint(signature(plan.spec.features), args.features)
        chunk = Chunk(plan.spec, raw, active=args.active, accept=args.accept)
        step = plan.step(state, chunk)
        if args.command == "trace":
            result = trace(step, args.lane, args.head, args.row)
            _print({"step": step.describe(), "oracle": result.describe()})
            return
        if args.command == "inputs":
            receipt = write_checkpoint(args.output, step.inputs, metadata={"step_sha256": step.digest})
            _print({"step": step.describe(), "tensors": dict(receipt.digests)})
            return
        result = check(step, tolerance=rv64.Tolerance(args.rtol, args.atol))
        context, final = result.context, result.state
        record = result.describe()
    if args.context is not None:
        receipt = write_checkpoint(args.context, {"context": context},
                                   metadata={"state_sha256": final.digest})
        record["outputs"] = dict(receipt.digests)
    record["snapshot_sha256"] = save(final, args.output)
    _print(record)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-kv", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, func, caption):
        cmd = commands.add_parser(name, help=caption, allow_abbrev=False)
        cmd.set_defaults(func=func)
        if func is _source:
            cmd.add_argument("spec", type=Path, help="JSON layer geometry")
        else:
            cmd.add_argument("cache", type=Path, help="incoming checkpoint directory")
            cmd.add_argument("--sha256", action=_Once, help="pin incoming checkpoint digest")
        if name not in ("status", "trace"):
            cmd.add_argument("-o", "--output", type=Path, required=True, action=_Once, help="new output")
        return cmd

    command("graph", _source, "emit a generic TensorIR graph for this cache geometry")
    empty = command("empty", _source, "create a checkpoint with no retained keys")
    empty.add_argument("--position", nargs="+", type=int, action=_Once)
    command("status", _state, "reconstruct a compact checkpoint and print cache identities")
    fork = command("fork", _state, "copy or reset lanes, allowing repeated parents for beam expansion")
    fork.add_argument("--parent", nargs="+", required=True, action=_Once, help="zero-based lane or new")
    rewind = command("rewind", _state, "remove a suffix if all required keys remain")
    rewind.add_argument("--remove", nargs="+", required=True, type=int, action=_Once)
    transfer_cmd = command("transfer", _state, "prepare a compatible specialization for shorter queries")
    transfer_cmd.add_argument("--spec", required=True, action=_Once, type=Path)
    for key, caption in (("trace", "inspect one active attention distribution"),
                         ("inputs", "write exact launch inputs including position coefficients"),
                         ("check", "interpret one TensorIR step and verify its successor"),
                         ("prefill", "check a long prompt across ragged streaming calls")):
        cmd = command(key, _invoke, caption)
        cmd.add_argument("--features", type=Path, required=True, action=_Once)
        cmd.add_argument("--active", type=int, nargs="+", required=key == "prefill", action=_Once)
        if key != "prefill":
            cmd.add_argument("--accept", type=int, nargs="+", action=_Once)
        if key == "trace":
            for name in ("lane", "head", "row"):
                cmd.add_argument("--"+name, type=int, required=True, action=_Once)
        if key in ("check", "prefill"):
            cmd.add_argument("--atol", type=float, default=DEFAULT_TOLERANCE.atol)
            cmd.add_argument("--rtol", type=float, default=DEFAULT_TOLERANCE.rtol)
            cmd.add_argument("--context", type=Path, action=_Once, help="additional output checkpoint")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        args.func(args)
    except (ArithmeticError, OSError, ValueError, ImportError, RuntimeError) as exc:
        print(f"aigpu-kv: {exc}", file=sys.stderr)
        return 1
    return 0
