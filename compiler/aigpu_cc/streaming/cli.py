# SPDX-License-Identifier: Apache-2.0
"""Plan, execute and verify windowed Einstein contractions."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path
import sys

from .. import rv64, simt
from ..bundle import publish_new
from ..ir import InvalidIR, dumps, format_ir
from ..ir.codec import encode_json
from ..ir.types import integer
from ..passes.einsum import Budget

from .comparison import compare
from .coverage import boundaries
from .execution import Native, Quota, interpret
from .probes import ProbeLimits, Query, probe
from .request import read_request, write_request
from .verification import check


def _print(value):
    print(encode_json(value, pretty=True).decode("ascii"), end="")


def _plan(args, plan):
    if args.freeze is not None:
        write_request(args.freeze, plan)
    _print({**plan.describe(), "plan_sha256": plan.digest()})
    return 0


def _tile(args, plan):
    index = args.index
    if args.point is not None:
        if len(args.point) != len(plan.grid.names):
            raise InvalidIR("--point needs one global coordinate per label in loop order")
        index = plan.grid.index(dict(zip(plan.grid.names, args.point)))
    _print(plan.inspect(index))
    return 0


def _compile(args, plan):
    item = plan.variants[integer(args.variant, "variant", 0, len(plan.variants)-1)]
    if args.text:
        payload = (format_ir(item.graph)+"\n").encode("ascii")
    else:
        payload = dumps(item.graph, pretty=True)
    publish_new(args.output, payload)
    _print(item.describe())
    return 0


def _reference(args, plan):
    result = interpret(plan, args.inputs, args.output)
    _print(result.describe())
    return 0


def _native(args, plan):
    block = args.block
    warp = simt.WarpPolicy(staging="both", slots=2) if args.wmma else None
    options = rv64.Options(block=block, max_blocks=args.max_blocks, wmma=warp,
                           mode="serial" if args.serial else "grouped")
    quota = Quota(args.invocations, args.launches, args.arena_traffic, args.estimated_work)
    return Native(plan, options, quota=quota)


def _estimate(args, plan):
    _print(_native(args, plan).describe())
    return 0


def _run(args, plan):
    tolerance = None
    if args.check:
        tolerance = rv64.Tolerance(args.rtol if args.rtol is not None else 0.,
                                   args.atol if args.atol is not None else 0.)
    elif args.atol is not None or args.rtol is not None:
        raise InvalidIR("--atol and --rtol require --check for a device run")
    prepared = _native(args, plan)
    env = rv64.Environment.open(args.build, args.runtime)
    cache = rv64.Cache(args.cache, env)
    with rv64.Session(env, build_timeout_s=args.timeout) as session:
        receipt = prepared.run(args.inputs, args.output, cache, session,
                               require_cached=args.require_cached, timeout_s=args.timeout,
                               check=tolerance)
    _print(receipt.describe())
    return 0


def _check(args, plan):
    tolerance = rv64.Tolerance(args.rtol, args.atol)
    budget = Budget(args.oracle_work, args.oracle_bytes)
    result = check(plan, args.inputs, args.output, tolerance=tolerance,
                   budget=budget, max_bytes=args.max_bytes)
    _print(result.describe())
    return 0 if result.passed else 3


def _query(text):
    name, colon, indices = text.partition(":")
    if not name or not colon:
        raise InvalidIR("use --at name:i,j for a matrix, name: for a scalar")
    parts = indices.split(",") if indices else []
    if len(parts) > 8 or any(not p.isascii() or not p.isdecimal() for p in parts):
        raise InvalidIR("expected nonnegative integer coordinates")
    return Query(name, tuple(map(int, parts)))


def _probe(args, plan):
    limits = ProbeLimits(**{k: getattr(args, k) for k in asdict(ProbeLimits())})
    queries = [_query(t) for t in args.at] if args.at else boundaries(plan, args.boundaries)
    result = probe(plan, args.inputs, args.output, queries,
                   limits=limits, tolerance=rv64.Tolerance(args.rtol, args.atol))
    _print(result.describe())
    return 0 if result.passed else 3


def _compare(args, plan):
    against = None if args.against is None else read_request(args.against)
    result = compare(plan, args.reference, args.output, against=against,
                     tolerance=rv64.Tolerance(args.rtol, args.atol), chunk_bytes=args.chunk_bytes,
                     max_bytes=args.max_bytes, max_chunks=args.max_chunks)
    _print(result.describe())
    return 0 if result.passed else 3


def _device(cmd):
    cmd.add_argument("--block", type=int, default=16)
    cmd.add_argument("--max-blocks", type=int, default=32)
    cmd.add_argument("--wmma", action="store_true", help="cooperative local products with two staged slots")
    cmd.add_argument("--serial", action="store_true", help="submit and fence every launch individually")
    for key, value in asdict(Quota()).items():
        cmd.add_argument("--"+key.replace("_", "-"), type=int, default=value)


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(required=True)

    def add(name, description, function):
        cmd = commands.add_parser(name, help=description, allow_abbrev=False)
        cmd.add_argument("request", type=Path)
        cmd.add_argument("--plan-sha256", help="pin the complete typed plan")
        cmd.set_defaults(fn=function)
        return cmd

    planning = add("plan", "admit window sizes, work, IO and scratch bytes", _plan)
    planning.add_argument("--freeze", type=Path, help="write an explicit-path request")
    tile = add("tile", "locate one block or a set of global subscripts", _tile)
    group = tile.add_mutually_exclusive_group(required=True)
    group.add_argument("--index", type=int)
    group.add_argument("--point", nargs="*", type=int, help="global indices in loop order")
    emit = add("compile", "emit one reusable TensorIR shape variant", _compile)
    emit.add_argument("--variant", type=int, required=True)
    emit.add_argument("-o", "--output", type=Path, required=True)
    emit.add_argument("--text", action="store_true", help="printable graph in place of JSON")
    host = add("reference", "run the bounded host interpreter", _reference)
    _device(add("estimate", "lower and admit the RV64 workload before building", _estimate))
    device = add("run", "build all variants and invoke SimX tile by tile", _run)
    _device(device)
    device.add_argument("--build", type=Path, required=True)
    device.add_argument("--runtime", type=Path)
    device.add_argument("--cache", type=Path, required=True)
    device.add_argument("--require-cached", action="store_true")
    device.add_argument("--timeout", type=int, default=120, help="seconds per compilation, load or tile run")
    device.add_argument("--check", action="store_true", help="compare every invocation to the host")
    full = add("check", "verify all small outputs against exact products", _check)
    full.add_argument("--max-bytes", type=int, default=256 << 20)
    full.add_argument("--oracle-work", type=int, default=Budget().work)
    full.add_argument("--oracle-bytes", type=int, default=Budget().bytes)
    sample = add("probe", "verify selected coordinates with bounded page reads", _probe)
    selection = sample.add_mutually_exclusive_group(required=True)
    selection.add_argument("--at", action="append", help="one result position, e.g. dx1:3,2")
    selection.add_argument("--boundaries", type=int, help="choose up to N positions per result")
    for key, value in asdict(ProbeLimits()).items():
        sample.add_argument("--"+key.replace("_", "-"), type=int, default=value)
    for cmd in (host, device, full, sample):
        cmd.add_argument("--inputs", type=Path, required=True, help="source checkpoint")
        cmd.add_argument("--output", type=Path, required=True, help="result checkpoint")
    diff = add("compare", "compare two output checkpoints in bounded chunks", _compare)
    diff.add_argument("--output", type=Path, required=True)
    diff.add_argument("--reference", type=Path, required=True)
    diff.add_argument("--against", type=Path, help="reference checkpoint's optional alternate request")
    diff.add_argument("--chunk-bytes", type=int, default=4 << 20)
    diff.add_argument("--max-bytes", type=int, default=1 << 40)
    diff.add_argument("--max-chunks", type=int, default=1 << 22)
    for cmd in (full, sample, device, diff):
        default = None if cmd is device else 0.0
        cmd.add_argument("--rtol", type=float, default=default)
        cmd.add_argument("--atol", type=float, default=default)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        plan = read_request(args.request)
        if args.plan_sha256 is not None and plan.digest() != args.plan_sha256:
            raise InvalidIR("request differs from the supplied plan digest")
        return args.fn(args, plan)
    except (ArithmeticError, OSError, ValueError, RuntimeError, rv64.CacheMiss) as exc:
        print(f"stream: {exc}", file=sys.stderr)
        return 2
