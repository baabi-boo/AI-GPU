# SPDX-License-Identifier: Apache-2.0
"""Plan static Einstein contractions and check the lowered programs on the host or SimX."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from ... import autodiff as ad, rv64, simt
from ...bundle import publish_new
from ...ir import InvalidIR, dumps, format_ir
from ...ir.codec import encode_json

from .native import Benchmark, Quota
from .oracle import Budget
from .program import Case, Program
from .request import read_request, write_request
from .routing import Routing
from .witness import witness


def _publish(data):
    print(encode_json(data, pretty=True).decode("ascii"), end="")


def _choice(args, plan):
    digest = plan.digest(args.choice)
    if args.tree_sha256 is not None and args.tree_sha256 != digest:
        raise InvalidIR("contraction tree differs from supplied digest")
    return digest


def _plan(args, plan):
    digest = _choice(args, plan)
    report = plan.describe(choice=args.choice, details=args.details)
    if args.freeze:
        write_request(args.freeze, plan, choice=args.choice)
    _publish({**report, "tree_sha256": digest})
    return 0


def _route(args, plan):
    _choice(args, plan)
    routing = Routing(plan.equation)
    record = witness(plan, args.output_index, args.summand, choice=args.choice)
    _publish({**routing.describe(), "point": record.summand.describe(),
              "tree_sha256": record.path_sha256, "visits": record.describe()["visits"]})
    return 0


def _ad(args):
    if args.reduced_gradients:
        if not args.gradients:
            raise InvalidIR("--reduced-gradients requires --gradients")
        return ad.Policy(low_precision_products=True)
    return None


def _program(args, plan):
    _choice(args, plan)
    return Program(plan, args.choice, gradients=args.gradients, differentiation=_ad(args))


def _compile(args, plan):
    program = _program(args, plan)
    data = dumps(program.graph, pretty=True)
    if args.text:
        data = (format_ir(program.graph)+"\n").encode("ascii")
    publish_new(args.output, data)
    _publish(program.describe())
    return 0


def _case(args, plan):
    budget = Budget(args.oracle_work, args.oracle_bytes)
    case = Case.load(plan.equation, args.inputs, gradients=args.gradients,
                     budget=budget, max_bytes=args.read_bytes)
    if args.case_sha256 is not None and case.digest() != args.case_sha256:
        raise InvalidIR("case differs from supplied digest")
    return case


def _reference(args, plan):
    from ...frontend import write_checkpoint

    program = _program(args, plan)
    tolerance = rv64.Tolerance(args.rtol, args.atol)
    case = _case(args, plan)
    results = program.interpret(case)
    comparison = program.check(case, results, tolerance)
    if comparison.passed and args.output:
        write_checkpoint(args.output, program.public(results),
                         metadata={"case_sha256": case.digest(), "tree_sha256": plan.digest(args.choice)})
    _publish({
        "program": program.describe(), "case": case.describe(),
        "case_sha256": case.digest(), "verification": comparison.describe(),
    })
    return 0 if comparison.passed else 3


def _design(args, plan):
    warp = simt.WarpPolicy() if args.wmma else None
    options = rv64.Options(block=args.block, max_blocks=args.max_blocks, wmma=warp)
    quota = Quota(args.paths, args.invocations, args.work, args.arena_bytes)
    return Benchmark(plan, choices=args.choices, gradients=args.gradients,
                     differentiation=_ad(args), repetitions=args.repetitions, options=options,
                     tolerance=rv64.Tolerance(args.rtol, args.atol), quota=quota)


def _estimate(args, plan):
    _publish(_design(args, plan).describe())
    return 0


def _measurement(args, plan):
    benchmark = _design(args, plan)
    case = _case(args, plan)
    if args.command == "measure":
        env = rv64.Environment.open(args.build, args.runtime)
        cache = rv64.Cache(args.cache, env)
        with rv64.Session(env, build_timeout_s=args.timeout) as session:
            report = benchmark.measure(case, args.archive, cache, session, timeout_s=args.timeout,
                                       require_cached=args.require_cached)
    else:
        report = benchmark.replay(case, args.archive, expected_sha256=args.report_sha256,
                                  timeout_s=args.timeout)
    _publish({**report.describe(), "report_sha256": report.digest(), "case_sha256": case.digest()})
    return 0 if report.accepted else 3


def _single(parser):
    parser.add_argument("--choice", type=int, default=0, help="index in the optimization frontier")
    parser.add_argument("--tree-sha256", help="pin the expression and selected lowering")


def _gradients(parser):
    parser.add_argument("--gradients", action="store_true", help="include all input adjoints")
    parser.add_argument("--reduced-gradients", action="store_true",
                        help="permit low precision product operands in the reverse pass")


def _tolerance(parser):
    parser.add_argument("--rtol", type=float, default=0., help="relative to the correctly rounded result")
    parser.add_argument("--atol", type=float, default=0., help="additive tolerance")


def _inputs(parser):
    parser.add_argument("--inputs", required=True, type=Path, help="safetensors with x0, x1, ... and optional seed")
    parser.add_argument("--read-bytes", type=int, default=256 << 20)
    parser.add_argument("--oracle-work", type=int, default=Budget().work)
    parser.add_argument("--oracle-bytes", type=int, default=Budget().bytes)
    parser.add_argument("--case-sha256", help="pin the example and independent exact result")


def _sweep(parser):
    _gradients(parser)
    _tolerance(parser)
    parser.add_argument("--choices", type=int, nargs="+", help="selected path indices, default all")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--block", type=int, default=rv64.Options().block)
    parser.add_argument("--max-blocks", type=int, default=rv64.Options().max_blocks)
    parser.add_argument("--wmma", action="store_true", help="require WMMA for the graph's matmuls")
    limits = Quota()
    parser.add_argument("--paths", type=int, default=limits.paths, help="maximum number of chosen paths")
    parser.add_argument("--invocations", type=int, default=limits.invocations)
    parser.add_argument("--work", type=int, default=limits.estimated_work)
    parser.add_argument("--arena-bytes", type=int, default=limits.arena_bytes)


def parser():
    root = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def add(name, help_text, fn):
        cmd = commands.add_parser(name, help=help_text, allow_abbrev=False)
        cmd.add_argument("request", type=Path)
        cmd.set_defaults(run=fn)
        return cmd

    plan = add("plan", "search the declared tree space or reprice an explicit path", _plan)
    _single(plan)
    plan.add_argument("--details", action="store_true", help="show local SSA operations")
    plan.add_argument("--freeze", type=Path, help="write the chosen path as a new request")
    trace = add("route", "map a summand to original operand offsets", _route)
    _single(trace)
    trace.add_argument("output_index", type=int)
    trace.add_argument("--summand", type=int, default=0)
    build = add("compile", "emit a checked TensorIR graph for a selected contraction", _compile)
    _single(build)
    _gradients(build)
    build.add_argument("-o", "--output", type=Path, required=True)
    build.add_argument("--text", action="store_true", help="printable assembly instead of TensorIR JSON")
    host = add("reference", "compare the lowered interpreter to the exact sum", _reference)
    _single(host)
    _gradients(host)
    _tolerance(host)
    _inputs(host)
    host.add_argument("-o", "--output", type=Path, help="save accepted value and gradient tensors")
    _sweep(add("estimate", "admit all selected RV64 options before launch", _estimate))
    run = add("measure", "run candidate paths on SimX and rank accepted results", _measurement)
    check = add("replay", "recompute all path checks and ranking from an existing archive", _measurement)
    for item in (run, check):
        _sweep(item)
        _inputs(item)
        item.add_argument("--archive", required=True, type=Path)
        item.add_argument("--timeout", type=int, default=120, help="seconds per build, load or launch")
    run.add_argument("--build", type=Path, required=True)
    run.add_argument("--runtime", type=Path)
    run.add_argument("--cache", type=Path, required=True)
    run.add_argument("--require-cached", action="store_true")
    check.add_argument("--report-sha256", help="pin the entire benchmark report")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.run(args, read_request(args.request))
    except (ArithmeticError, OSError, ValueError, RuntimeError, rv64.CacheMiss) as exc:
        print(f"einsum: {exc}", file=sys.stderr)
        return 2
