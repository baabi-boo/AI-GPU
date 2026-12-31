# SPDX-License-Identifier: Apache-2.0
"""Inspect, calibrate, trace and physically replay two-of-four matrix programs."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import re
import sys

from .. import sparse
from ..artifacts import read_inputs
from ..bundle import read_file
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments, _source_options
from ..ir import InvalidIR, to_record
from ..ir.codec import decode_json, encode_json
from ..passes import CapacityError
from ..rv64x.matrix import MatrixType, Role
from ..simt.replay import ReplayLimits
from ..tile.trace import Range
from .compare import Tolerance
from .flash_verify import replay_scheduled
from .mx_cli import _word, add_limits
from .plan import Plan, lower
from .sparse_select import SparsePolicy, assess_sparse, select_sparse, verify_sparse
from .tile_cli import _cache, _memory_options


def assembly(plan: Plan):
    products = [s.sparse.text() for s in plan.stages if s.sparse]
    if not products:
        raise InvalidIR("module has no sparse two-of-four products")
    return "\n\n".join(products)


def _stage(plan, name):
    stages = {s.operation.name: s for s in plan.stages if s.sparse}
    if name is None and len(stages) == 1:
        return next(iter(stages.values()))
    if name not in stages:
        raise InvalidIR("choose a sparse --node from " + ", ".join(stages))
    return stages[name]


def _decode(args):
    if args.format:
        op = sparse.Instruction(MatrixType(args.format))
        result = op.describe()
    else:
        words = tuple(map(_word, args.words))
        op = sparse.Instruction.decode(words[-1])
        result = op.describe()
        if len(words) == 2:
            load = sparse.Load.decode(words[0])
            if load.matrix != op:
                raise InvalidIR("selector load and matrix format disagree")
            result["load"] = load.describe()
        elif len(words) != 1:
            raise InvalidIR("expected WMMA_SP or TCU_LD and WMMA_SP in order")
    if args.expand:
        result["operations"] = [
            {**m.describe(), "lanes": [
                {"result": m.destination(lane), "sources": [m.sources(lane, k) for k in range(2)]}
                for lane in range(8)
            ]} for m in sparse.micro_ops()
        ]
    _print(result)


def _packet(args):
    kind = MatrixType(args.format)
    packet = sparse.Packet.read(kind, read_file(args.file, limit=32, exact=True))
    _print(packet.describe())


def _snapshot(path):
    limit = 64 << 10
    return decode_json(read_file(path, limit=limit), limit=limit)


def _execute(args):
    issue = sparse.Issue.parse(_snapshot(args.issue))
    if args.observed is None:
        if args.max_errors is not None:
            raise InvalidIR("max-errors requires an observed fragment")
        _print(issue.run().describe())
    else:
        observed = sparse.Fragment.parse(Role.C, _snapshot(args.observed))
        report = sparse.compare(issue, observed, max_errors=8 if args.max_errors is None else args.max_errors)
        _print(report)
        if not report["equal"]:
            raise InvalidIR("sparse destination register mismatch")


def _projection(args):
    projection = sparse.Projection.find(_load_graph(args), args.node, side=args.side)
    if args.analysis == "projection":
        _print(projection.describe())
        return
    if args.analysis == "convert":
        result = projection.compress(mode=args.method, layout=args.layout)
        _print(to_record(result.graph) if args.graph_only else result.describe())
        return
    options = args.make_options(args)
    policy = SparsePolicy(Tolerance(args.rtol, args.atol), replay=ReplayLimits(args.matrix_limit, args.output_limit),
                          max_input_bytes=args.arena_limit, require_saving=args.require_saving)
    count = 1+len(args.extra_inputs)
    valid = args.validation if args.analysis == "fit" else ()
    policy.admit(projection, count+len(valid))
    if args.analysis == "fit":
        fitter = sparse.FitPolicy(args.refit, args.ridge, args.vector_limit, args.element_limit, args.fit_work)
        fitter.admit(projection.geometry, (projection.feature_type,)*count)

    def read(paths):
        return tuple(read_inputs(projection.graph, path, limit=args.arena_limit) for path in paths)

    feeds = (_read_arguments(projection.graph, args), *read(args.extra_inputs))
    if args.analysis == "fit":
        params = dict(fit=fitter, policy=policy, options=options, validation=read(valid))
        if args.sha256 is not None:
            assessment = verify_sparse(projection, feeds, expected_sha256=args.sha256, **params)
        else:
            assessment = select_sparse(projection, feeds, **params)
    else:
        result = projection.compress(mode=args.method, layout=args.layout)
        assessment = assess_sparse(result, feeds, policy=policy, options=options)
    if not args.graph_only:
        _print({"assessment_sha256": assessment.digest(), **assessment.describe()})
    if not assessment.passed:
        raise InvalidIR("sparse candidate failed the storage or arithmetic checks")
    if args.graph_only:
        _print(to_record(assessment.checked_graph()))


def _point(args, rank):
    fields = args.point.split(",")
    if len(fields) != rank or any(not re.fullmatch("[0-9]{1,10}", v) for v in fields):
        raise InvalidIR("expected full comma-separated coordinates in output order")
    return tuple(map(int, fields))


def _traffic(plan, stage, args):
    program = stage.sparse
    slots = plan.scheduled.plan.storage
    keys = (*stage.operation.inputs, stage.operation.name)
    bases = sparse.Addresses.bind(program, {key: slots[key].offset for key in keys})
    scope = Range(args.first, args.count, args.request_limit)
    params = dict(bases=bases, scope=scope, local=not args.global_only)
    if args.analysis == "locality":
        _print(sparse.analyze(program, model=_cache(args), **params).describe())
    else:
        for request in sparse.requests(program, **params):
            sys.stdout.buffer.write(encode_json(request.describe()).rstrip(b"\n")+b"\n")


def _example(plan, stage, args):
    if plan.scheduled.plan.nbytes > args.arena_limit:
        raise CapacityError("sparse replay arena exceeds the host limit")
    limits = ReplayLimits(args.matrix_limit, args.output_limit)
    inputs = _read_arguments(plan.source, args)
    prefix = replay_scheduled(plan, inputs, matrix_limits=limits, operands=stage)
    if stage is None:
        _print(prefix.describe())
        return
    program = stage.sparse
    p = program.problem
    if args.analysis == "route":
        packed = sparse.Packed(*(prefix.outputs[key] for key in p.operation.inputs[:2]), p.k)
        point = _point(args, p.operation.type.rank)
        _print(sparse.explain(program, packed, point, args.k).describe())
        return
    prefix.reserve(limits, instructions=args.step+1, outputs=64)
    issue = sparse.capture(program, prefix.outputs, args.ordinal, args.warp, args.step, limits=limits)
    if args.analysis == "capture":
        _print(issue.describe() if args.part == "input" else issue.run().describe())
    else:
        _print({
            "instruction": program.instruction.describe(),
            "packet": issue.load.describe(),
            "warp_row": args.row, "warp_column": args.column,
            "steps": [s.describe() for s in issue.explain(args.row, args.column)],
        })


def _run(args):
    plan = lower(_load_graph(args), args.make_options(args))
    action = args.analysis
    if action == "ir":
        print(assembly(plan))
        return
    if action == "simulate":
        _example(plan, None, args)
        return
    stage = _stage(plan, args.node)
    program = stage.sparse
    if action == "search":
        choices = sparse.search(program.problem, stage.block, plan.options.sparse,
                                max_blocks=plan.options.max_blocks, max_work=plan.options.max_work)
        _print({"selected": program.describe(), "isolated_candidates": [p.describe() for p in choices]})
    elif action == "item":
        _print(program.grid.task(args.index).describe())
    elif action == "destination":
        owner, dest = program.grid.owner(_point(args, stage.operation.type.rank))
        slot = plan.scheduled.plan.storage[stage.operation.name]
        _print({"task": owner.describe(), "destination": asdict(dest), "arena_byte": slot.offset+dest.byte})
    elif action == "local":
        _print(program.storage.lookup(args.byte))
    elif action == "selector":
        transfer = sparse.Window(program, args.ordinal, args.step).selector(args.word)
        _print(asdict(transfer))
    elif action in ("requests", "locality"):
        _traffic(plan, stage, args)
    else:
        _example(plan, stage, args)


def add_diagnostics(root, source_options, options):
    commands = root.add_subparsers(dest="analysis", required=True)

    def add(key, text, function=_run):
        cmd = commands.add_parser(key, allow_abbrev=False, help=text)
        cmd.set_defaults(func=function)
        return cmd

    formats = [v.value for v in MatrixType]
    decode = add("decode", "decode a sparse matrix word and optional selector load", _decode)
    choice = decode.add_mutually_exclusive_group(required=True)
    choice.add_argument("--format", choices=formats, action=_Once)
    choice.add_argument("--words", nargs="+", action=_Once, help="instruction words in hexadecimal")
    decode.add_argument("--expand", action="store_true")
    packet = add("packet", "decode 32 bytes of little-endian selector data", _packet)
    packet.add_argument("file", type=Path)
    packet.add_argument("--format", required=True, choices=formats, action=_Once)
    run = add("execute", "replay a register capture and optionally check the result", _execute)
    run.add_argument("issue", type=Path)
    run.add_argument("--observed", type=Path, action=_Once)
    run.add_argument("--max-errors", type=int, action=_Once)

    for name, help_text in (("projection", "inspect a static weight side"),
                            ("convert", "pack a dense projection without qualification"),
                            ("assess", "compare a packed variant with the unmodified graph"),
                            ("fit", "select masks on a corpus and confirm complete outputs")):
        cmd = add(name, help_text, _projection)
        qualified = name in ("fit", "assess")
        if qualified:
            source_options(cmd)
            cmd.set_defaults(sparse=True, make_options=options)
            _input_options(cmd, bundle=False)
            add_limits(cmd)
            cmd.add_argument("--extra-inputs", action="append", type=Path, default=[])
            cmd.add_argument("--rtol", type=float, default=0.)
            cmd.add_argument("--atol", type=float, default=0.)
            cmd.add_argument("--require-saving", action="store_true")
        else:
            _source_options(cmd)
        cmd.add_argument("--node", action=_Once)
        cmd.add_argument("--side", choices=("left", "right"), default="right")
        if name != "projection":
            cmd.add_argument("--graph-only", action="store_true")
        if name in ("convert", "assess"):
            cmd.add_argument("--method", choices=("exact", "magnitude"), default="exact")
            cmd.add_argument("--layout", choices=("row", "column"), default="row")
        if name == "fit":
            defaults = sparse.FitPolicy()
            cmd.add_argument("--refit", action="store_true")
            cmd.add_argument("--ridge", type=float, default=0.)
            cmd.add_argument("--validation", type=Path, action="append", default=[])
            cmd.add_argument("--sha256", action=_Once)
            cmd.add_argument("--vector-limit", type=int, default=defaults.max_vectors)
            cmd.add_argument("--element-limit", type=int, default=defaults.max_elements)
            cmd.add_argument("--fit-work", type=int, default=defaults.max_work)

    def operation(name, text):
        cmd = add(name, text)
        source_options(cmd)
        cmd.set_defaults(sparse=True, make_options=options)
        if name not in ("simulate", "ir"):
            cmd.add_argument("--node", action=_Once)
        if name in ("simulate", "capture", "value", "route"):
            _input_options(cmd, bundle=False)
            add_limits(cmd)
        if name in ("selector", "capture", "value"):
            cmd.add_argument("--ordinal", type=int, default=0)
            cmd.add_argument("--step", type=int, default=0)
        if name in ("capture", "value"):
            cmd.add_argument("--warp", type=int, default=0)
        if name in ("route", "destination"):
            cmd.add_argument("--point", required=True, action=_Once)
        return cmd

    operation("ir", "list the sparse warp instructions")
    operation("search", "list static warp choices for an isolated product")
    operation("item", "decode a completion item").add_argument("--index", type=int, required=True)
    operation("destination", "identify the writer and output arena byte")
    operation("local", "identify a local byte").add_argument("--byte", type=int, required=True)
    operation("selector", "inspect a metadata copy").add_argument("--word", type=int, required=True)
    operation("route", "explain one selected or discarded term").add_argument("--k", type=int, required=True)
    operation("simulate", "replay every scheduled contraction")
    capture = operation("capture", "dump physical registers before or after a warp issue")
    capture.add_argument("--part", choices=("input", "output"), default="input")
    value = operation("value", "show both micro-ops for one warp output")
    value.add_argument("--row", type=int, required=True)
    value.add_argument("--column", type=int, required=True)
    for name in ("locality", "requests"):
        cmd = operation(name, "simulate logical memory requests with a strict request budget")
        cmd.add_argument("--first", type=int, default=0)
        cmd.add_argument("--count", type=int, action=_Once)
        cmd.add_argument("--global-only", action="store_true")
        cmd.add_argument("--request-limit", type=int, default=Range().limit)
        if name == "locality":
            _memory_options(cmd)
