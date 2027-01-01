# SPDX-License-Identifier: Apache-2.0
"""Emit, inspect, deploy and qualify trusted RV64 executables."""

from __future__ import annotations

import argparse
from dataclasses import fields
from pathlib import Path
import sys

from .. import rv64
from ..bundle import publish_new
from ..cli import _Once, _input_options, _print, _read_arguments
from ..rv64.build import sha256
from ..rv64.process import InvocationError
from .archive import Library
from .assessment import Budget, Case, Workload, assess, verify
from .dispatch import Decision, Request
from .encoding import require
from .flow import Flow
from .footprint import Constraints, PRIORITIES
from .pressure import Pressure
from .program import Program


def _pair_dict(pairs, label):
    result = {}
    for name, value in pairs:
        require(name not in result, f"repeated {label} {name!r}")
        result[name] = value
    return result


def _settings(cls, pairs):
    valid = {item.name for item in fields(cls)}
    values = _pair_dict(pairs, "limit")
    for name in values:
        require(name in valid, f"unknown {cls.__name__} limit {name!r}")
    return cls(**{name: int(value) for name, value in values.items()})


def _load(args, cls=Program):
    return cls.read(args.source, expected_sha256=args.sha256, timeout_s=args.timeout)


def _emit(args):
    module = _load(args, rv64.Module)
    program = Program.from_module(module, timeout_s=args.timeout)
    program.write(args.output)
    return program.describe()


def _inspect(args):
    program = _load(args)
    if args.format in ("control", "registers"):
        require(args.stage is not None, "supply --stage with a one-based stage number")
        flow = Flow.stage(program, args.stage)
        report = flow if args.format == "control" else Pressure(flow)
        return report.describe(blocks=not args.brief)
    require(args.stage is None and not args.brief, "stage and brief require control or registers")
    if args.format == "note":
        return program.note
    if args.format == "sections":
        return program.directory.describe()
    return program.describe()


def _image(args):
    program = _load(args)
    if args.section is not None:
        name = args.section
        data = program.section(name)
    else:
        name = args.format
        if name == "loader":
            data = program.loader
        elif name == "launch":
            data = program.module.plan.descriptor()
        else:
            data = program.module.vxbin
    publish_new(args.output, data)
    return {"elf_sha256": program.digest, "record": name, "bytes": len(data), "sha256": sha256(data)}


def _pack(args):
    paths = _pair_dict(args.program, "alias")
    library = Library.from_files(paths, timeout_s=args.timeout)
    library.write(args.output)
    return library.describe()


def _list(args):
    return _load(args, Library).describe()


def _extract(args):
    library = _load(args, Library)
    program = library[args.alias]
    program.write(args.output)
    return program.describe()


def _subset(args):
    part = _load(args, Library).subset(args.alias)
    part.write(args.output)
    return part.describe()


def _decision(args):
    library = _load(args, Library)
    fingerprint = library[args.like].graph_sha256 if args.like is not None else args.graph_sha256
    options = {"priorities": args.priority} if args.priority else {}
    request = Request(fingerprint, constraints=_settings(Constraints, args.limit),
                      aliases=args.only, **options)
    return Decision(library, request)


def _select(args):
    decision = _decision(args)
    if args.output is not None:
        decision.selected.program.write(args.output)
    return {"dispatch_sha256": decision.digest(), **decision.describe()}


def _arguments(programs, args):
    for program in programs:
        require(program.footprint.arena_bytes <= args.arena_limit,
                "compiled arena exceeds requested host limit")
    return _read_arguments(programs[0].module.plan.source, args)


def _session(args):
    environment = rv64.Environment.open(args.build, args.runtime)
    return rv64.Session(environment, build_timeout_s=args.timeout)


def _tolerance(args):
    return rv64.Tolerance(rtol=args.rtol, atol=args.atol, equal_nan=args.equal_nan)


def _run(args):
    program = _load(args)
    constraints = _settings(Constraints, args.limit)
    constraints.check(program.footprint)
    inputs = _arguments((program,), args)
    with _session(args) as session:
        result = program.run(session, inputs, args.output, timeout_s=args.timeout, constraints=constraints)
    return {"elf_sha256": program.digest, "run_sha256": result.digest(),
            "profile": rv64.Profile(program.module, result).describe()}


def _verify(args):
    program = _load(args)
    inputs = _arguments((program,), args)
    return program.verify(inputs, args.directory, expected_sha256=args.run_sha256,
                          tolerance=_tolerance(args)).describe()


def _workload(args):
    decision = _decision(args)
    first = decision.selected.program
    rest = (candidate.program for candidate in decision.order[1:])
    inputs = _arguments((first, *rest), args)
    return Workload(decision, (Case("sample", inputs),), tolerance=_tolerance(args),
                    budget=_settings(Budget, args.budget))


def _report(result):
    return {"assessment_sha256": result.digest(), **result.describe()}


def _assess(args):
    workload = _workload(args)
    with _session(args) as session:
        return _report(assess(workload, session, args.output, timeout_s=args.timeout))


def _replay(args):
    workload = _workload(args)
    result = verify(workload, args.directory, expected_sha256=args.assessment_sha256)
    if args.profile is not None:
        return result.profile("sample", args.profile).describe()
    return _report(result)


def _source(parser, help_text):
    parser.add_argument("source", type=Path, help=help_text)
    parser.add_argument("--sha256", action=_Once, help="pin input file or module digest")


def _output(parser, *, required=True):
    parser.add_argument("-o", "--output", type=Path, action=_Once, required=required,
                        help="new file or run directory")


def _chooser(parser):
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--like", action=_Once, metavar="ALIAS", help="use the graph of this member")
    group.add_argument("--graph-sha256", action=_Once)
    parser.add_argument("--priority", action="append", choices=PRIORITIES,
                        help="minimize static cost, repeat in priority order")
    parser.add_argument("--only", action="append", metavar="ALIAS",
                        help="restrict to an approved alias, repeat for each allowed alias")


def _limits(parser, option, cls):
    choices = ", ".join(item.name for item in fields(cls))
    parser.add_argument(option, action="append", nargs=2, metavar=("NAME", "MAXIMUM"), default=[],
                        help=f"set an integer ceiling on one of {choices}")


def parser():
    root = argparse.ArgumentParser(prog="python3 -m aigpu_cc.elf", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(required=True, dest="command")

    def command(name, help_text, handler):
        child = commands.add_parser(name, help=help_text, allow_abbrev=False)
        child.add_argument("--timeout", type=int, default=120,
                           help="seconds per artifact validation, runner build and native invocation")
        child.set_defaults(func=handler)
        if name == "emit":
            _source(child, "compiled native module directory")
        elif name in ("inspect", "image", "run", "verify"):
            _source(child, "deployment ELF")
        elif name != "pack":
            _source(child, "kernel library")
        if name in ("emit", "image", "pack", "extract", "subset", "run", "assess", "select"):
            _output(child, required=name != "select")
        if name in ("select", "assess", "replay"):
            _chooser(child)
        if name in ("run", "select", "assess", "replay"):
            _limits(child, "--limit", Constraints)
        if name in ("assess", "replay"):
            _limits(child, "--budget", Budget)
        if name in ("run", "verify", "assess", "replay"):
            _input_options(child, bundle=False)
        if name in ("run", "assess"):
            child.add_argument("--build", type=Path, action=_Once, required=True)
            child.add_argument("--runtime", type=Path, action=_Once)
        if name in ("verify", "assess", "replay"):
            child.add_argument("--atol", type=float, default=0.0)
            child.add_argument("--rtol", type=float, default=0.0)
            child.add_argument("--equal-nan", action="store_true")
        return child

    command("emit", "emit the linked module as a standalone ELF", _emit)
    inspect = command("inspect", "validate and examine ELF metadata or physical instructions", _inspect)
    inspect.add_argument("--format", choices=("summary", "note", "sections", "control", "registers"),
                         default="summary")
    inspect.add_argument("--stage", action=_Once, type=int)
    inspect.add_argument("--brief", action="store_true", help="omit per-block details")
    image = command("image", "recover one device upload, descriptor or section", _image)
    record = image.add_mutually_exclusive_group(required=True)
    record.add_argument("--section", action=_Once)
    record.add_argument("--format", action=_Once, choices=("loader", "vxbin", "launch"))
    pack = command("pack", "validate and pack named programs", _pack)
    pack.add_argument("--program", action="append", nargs=2, required=True, metavar=("ALIAS", "ELF"))
    command("list", "open the entire catalog and show named programs", _list)
    extract = command("extract", "copy out an executable by name", _extract)
    extract.add_argument("alias")
    subset = command("subset", "create a smaller independent library", _subset)
    subset.add_argument("alias", nargs="+")
    command("select", "diagnose costs and optionally export a static selection", _select)
    command("run", "execute on RV64 SimX and publish native readback", _run)
    verify_run = command("verify", "check native output against the source graph offline", _verify)
    verify_run.add_argument("directory", type=Path)
    verify_run.add_argument("--run-sha256", action=_Once)
    command("assess", "measure all admitted variants on one input and compare them", _assess)
    replay = command("replay", "revalidate every measurement and recompute the choice", _replay)
    replay.add_argument("directory", type=Path)
    replay.add_argument("--assessment-sha256", action=_Once)
    replay.add_argument("--profile", action=_Once, metavar="ALIAS", help="show this member's native counters")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        _print(args.func(args))
    except (rv64.DeviceError, InvocationError) as exc:
        print(f"aigpu-elf: {exc}", file=sys.stderr)
        return 2
    except rv64.Mismatch as exc:
        _print({"outcome": "mismatch", "comparisons": [v.describe() for v in exc.comparisons]})
        return 3
    except (ArithmeticError, ImportError, OSError, ValueError) as exc:
        print(f"aigpu-elf: {exc}", file=sys.stderr)
        return 1
    return 0
