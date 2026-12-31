# SPDX-License-Identifier: Apache-2.0
"""Plan, inspect, execute and check compressed rows against independent logical-row arithmetic."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path
import sys

from aigpu_cc import rv64
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.cli import _Once, _print
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.ir.types import integer

from .. import tuning
from ..contracts import require
from ..runtime import Reference, SimX
from ..tuning.policy import MAX_SPEC_BYTES
from .check import check
from .execution import execute, explain, simulate
from .files import publish, read_call, read_request, verify
from .screen import screen
from .search import Search


def _json(path):
    return decode_json(read_file(path, limit=MAX_SPEC_BYTES), limit=MAX_SPEC_BYTES)


def _program(args):
    return read_request(args.request, expected_sha256=args.program_sha256)


def _call(args):
    return read_call(_program(args), args.inputs, expected_sha256=args.call_sha256)


def _tolerance(args):
    return rv64.Tolerance(rtol=args.rtol, atol=args.atol)


def _schedule(program, args):
    config = program.config() if args.config is None else tuning.Config.parse(_json(args.config))
    require(not config.kwargs, "the ragged dispatcher owns all kernel constexpr choices")
    return config


def _search(args):
    space = tuning.Space.parse(_json(args.space))
    return Search(space, representatives=args.representatives)


def _plan(args):
    program = _program(args)
    _print({"program": program.describe(), "program_sha256": program.digest()})


def _route(args):
    program = _program(args)
    layout = program.layout
    if args.offset is not None:
        location = layout.route(args.offset)
    else:
        location = layout.position(*args.cell)
    _print(asdict(location))


def _explain(args):
    program = _program(args)
    _print(explain(program, config=_schedule(program, args)))


def _reserve(args):
    plan = _search(args).plan(_program(args))
    _print({"calibration": plan.describe(), "calibration_sha256": plan.digest()})


def _screen(args):
    report = screen(_call(args), _search(args), work=args.work, compared_bytes=args.compared_bytes)
    if args.accepted is not None:
        selected = report.narrow().space
        publish_new(args.accepted, encode_json(selected.describe()))
    _print({"screen": report.describe(), "screen_sha256": report.digest()})


def _finish(args, call, result):
    checks = check(call, result, tolerance=_tolerance(args))
    checks.raise_for_error()
    publish(args.output, result)
    _print({"verification": checks.describe(), "result": result.describe()})


def _host(args):
    call = _call(args)
    if args.command == "reference":
        result = execute(call, launch=Reference())
    else:
        result = simulate(call, config=_schedule(call.program, args))
    _finish(args, call, result)


def _native(args):
    tolerance = _tolerance(args)
    timeout = integer(args.timeout, "timeout", 1, 86400)
    call = _call(args)
    env = rv64.Environment.open(args.build, args.runtime)
    if args.command == "run":
        program = call.program
        config = _schedule(program, args)
        options = config.options(program.specialize(0))
        search = None
    else:
        search = _search(args)
    with SimX(env, cache=args.cache, build_timeout_s=timeout) as device:
        if search is None:
            launch = device.launch(options, compare=tolerance, require_cached=args.require_cached,
                                   timeout_s=timeout)
        else:
            launch = tuning.Tune(device, tuning.Store(args.store), reuse=args.reuse,
                                 require_measured=args.require_measured,
                                 require_cached=args.require_cached, timeout_s=timeout)
        result = execute(call, launch=launch, search=search)
    _finish(args, call, result)


def _verify(args):
    call = _call(args)
    comparisons = verify(call, args.results, tolerance=_tolerance(args))
    _print({"call_sha256": call.digest(), "comparisons": [part.describe() for part in comparisons]})


def parser():
    main = argparse.ArgumentParser(prog="aigpu-ragged", description=__doc__, allow_abbrev=False)
    commands = main.add_subparsers(required=True, dest="command")

    def add(name, help_text, function, *, schedule=False, search=False, data=False, native=False):
        p = commands.add_parser(name, help=help_text, allow_abbrev=False)
        p.set_defaults(function=function)
        p.add_argument("request", type=Path)
        p.add_argument("--program-sha256", action=_Once)
        if data or function is _screen:
            p.add_argument("--inputs", type=Path, action=_Once, required=True)
            p.add_argument("--call-sha256", action=_Once)
        if data:
            p.add_argument("--atol", type=float, default=0.)
            p.add_argument("--rtol", type=float, default=0.)
            if function is not _verify:
                p.add_argument("-o", "--output", type=Path, action=_Once, required=True)
        if schedule:
            p.add_argument("--config", type=Path, action=_Once, help="one scheduling Config in JSON")
        if search:
            p.add_argument("--space", type=Path, action=_Once, required=True)
            p.add_argument("--representatives", type=int, default=2)
        if native:
            p.add_argument("--build", type=Path, required=True, action=_Once)
            p.add_argument("--runtime", type=Path, action=_Once)
            p.add_argument("--cache", type=Path, required=True, action=_Once)
            p.add_argument("--timeout", type=int, default=120)
            p.add_argument("--require-cached", action="store_true")
            if search:
                p.add_argument("--store", type=Path, required=True, action=_Once)
                p.add_argument("--require-measured", action="store_true")
                p.add_argument("--reuse", choices=("signature", "exact"), default="exact")
        return p

    add("plan", "resolve the constrained padding frontier", _plan)
    route = add("route", "map a live offset or physical cell to its owner", _route)
    group = route.add_mutually_exclusive_group(required=True)
    group.add_argument("--offset", type=int, action=_Once)
    group.add_argument("--cell", type=int, nargs=3, metavar=("TILE", "PROGRAM", "COLUMN"), action=_Once)
    add("explain", "lower every dense specialization and estimate traffic", _explain, schedule=True)
    add("reserve", "admit a calibration campaign without running it", _reserve, search=True)
    test = add("screen", "check complete logical rows against a set of cooperative schedules",
               _screen, search=True)
    test.add_argument("--work", type=int, default=500_000_000)
    test.add_argument("--compared-bytes", type=int, default=512 << 20)
    test.add_argument("--accepted", type=Path, action=_Once, help="publish narrowed scheduling space")
    add("reference", "evaluate unscheduled TensorIR on the host", _host, data=True)
    add("simulate", "replay the cooperative arithmetic on the host", _host, data=True, schedule=True)
    add("run", "execute on SimX using one physical schedule", _native, data=True, schedule=True, native=True)
    add("tune", "calibrate and execute on SimX", _native, data=True, search=True, native=True)
    audit = add("verify", "check compressed outputs on the host", _verify, data=True)
    audit.add_argument("--results", type=Path, action=_Once, required=True)
    return main


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        args.function(args)
    except (rv64.DeviceError, rv64.InvocationError) as exc:
        print(f"aigpu-ragged: {exc}", file=sys.stderr)
        return 2
    except (rv64.Mismatch, tuning.Disagreement) as exc:
        _print({"outcome": "mismatch", "comparisons": [c.describe() for c in exc.comparisons]})
        return 3
    except (ArithmeticError, tuning.MissingDecision, rv64.CacheMiss, ImportError, OSError, ValueError) as exc:
        print(f"aigpu-ragged: {exc}", file=sys.stderr)
        return 1
    return 0
