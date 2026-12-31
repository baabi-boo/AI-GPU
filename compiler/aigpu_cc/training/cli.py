# SPDX-License-Identifier: Apache-2.0
"""Compile and run a bounded training segment, replay readbacks or export learned weights."""

from __future__ import annotations

import argparse
from dataclasses import asdict, fields
from pathlib import Path
import sys

from ..artifacts import read_inputs
from ..bundle import publish_new, read_file
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments, _source_options
from ..ir import InvalidIR, dumps, fingerprint
from ..ir.types import MAX_ADDRESS, integer
from .config import MAX_RECIPE, Recipe
from .data import Dataset, Sampling, signature
from .executor import Native, Reference
from .models import average, changes, export_weights, freeze
from .program import Program
from .progress import Criteria
from .sequence import RunBudget, replay, train


def _program(args):
    policy = Recipe.loads(read_file(args.recipe, limit=MAX_RECIPE))
    return Program(_load_graph(args), policy, max_state_bytes=args.state_limit)


def _state(program, args):
    return program.read(args.state, max_bytes=args.state_limit, expected_sha256=args.state_sha256)


def _graph(args):
    program = _program(args)
    if args.command == "emit":
        publish_new(args.output, dumps(program.graph))
    _print({"program_sha256": program.digest, **program.describe()})


def _init(args):
    program = _program(args)
    parameters = _read_arguments(signature(program.parameter_types), args)
    state = program.initial(parameters)
    state.write(args.output, max_shard_bytes=args.shard_bytes)
    _print(state.describe())


def _model(args):
    program = _program(args)
    state = _state(program, args)
    if args.command == "status":
        _print(state.describe())
    elif args.command == "freeze":
        graph = freeze(program, state, outputs=args.result)
        publish_new(args.output, dumps(graph))
        _print({"state_sha256": state.digest, "graph_sha256": fingerprint(graph),
                "inputs": [port.name for port in graph.inputs], "outputs": graph.outputs})
    elif args.command == "export":
        receipt = export_weights(state, args.output, masters=args.masters, max_shard_bytes=args.shard_bytes)
        _print({"state_sha256": state.digest, "weights": dict(receipt.digests),
                "shards": [s.filename for s in receipt.shards]})
    else:
        other = program.read(args.other, max_bytes=args.state_limit, expected_sha256=args.other_sha256)
        report = changes(state, other, include_optimizer=args.optimizer)
        _print({"before_sha256": state.digest, "after_sha256": other.digest,
                "changes": [r.describe() for r in report]})


def _average(args):
    program = _program(args)
    integer(args.total_bytes, "aggregate checkpoint bytes", 1, MAX_ADDRESS)
    integer(len(args.states), "number of states", 1, 4096)
    if len(args.states)*program.state_bytes > args.total_bytes:
        raise InvalidIR("state payloads exceed aggregate checkpoint byte limit")
    states = [program.read(path, max_bytes=args.state_limit) for path in args.states]
    result = average(program, states, weights=args.coefficient, masters=not args.model_precision,
                     max_bytes=args.total_bytes)
    result.write(args.output, max_shard_bytes=args.shard_bytes)
    _print({**result.describe(), "sources": [item.digest for item in states]})


def _settings(kind, args):
    options = {f.name: getattr(args, f.name) for f in fields(kind)
               if getattr(args, f.name, None) is not None}
    return kind(**options)


def _batches(program, state, budget, args):
    paths = args.batch or args.raw_batch or []
    count = args.count if args.count is not None else max(1, len(paths))
    budget.admit(program, count)
    if args.dataset is not None:
        stream = Sampling(args.seed, args.tail or "drop")
        bank = Dataset.read(program, args.dataset, shared=args.shared, max_bytes=args.data_limit)
        return bank.batches(state, count, sampling=stream)
    if args.shared or args.seed is not None or args.tail is not None or args.data_limit is not None:
        raise InvalidIR("sampling, shared inputs and the data limit require --dataset")
    if not program.batch_types:
        if paths:
            raise InvalidIR("program has no microbatch input ports")
        return ({},)*count
    if not paths:
        raise InvalidIR("expected --dataset, --batch or --raw-batch")
    if len(paths) not in (1, count):
        raise InvalidIR("provide one repeated batch or one path per attempt")
    graph = signature(program.batch_types)
    per_batch = sum(p.type.nbytes for p in graph.inputs)
    if args.raw_batch:
        data = [read_inputs(graph, path, limit=per_batch) for path in paths]
    else:
        from ..frontend import read_checkpoint
        data = [read_checkpoint(graph, path, max_bytes=per_batch) for path in paths]
    return data*count if len(paths) == 1 else data


def _target(args):
    from ..rv64 import Module, Tolerance
    if args.target == "reference":
        if any(getattr(args, key, None) is not None for key in
               ("module", "module_sha256", "timeout", "runtime", "build", "atol", "rtol")):
            raise InvalidIR("native options require --target simx-rv64")
        if args.compare or args.equal_nan:
            raise InvalidIR("only native training supports comparison")
        return None, None, None
    if args.module is None:
        raise InvalidIR("simx-rv64 requires --module for the emitted training graph")
    if not args.compare and (args.atol is not None or args.rtol is not None or args.equal_nan):
        raise InvalidIR("comparison tolerances require --compare")
    tolerance = Tolerance(args.rtol or 0., args.atol or 0., args.equal_nan) if args.compare else None
    timeout = 300 if args.timeout is None else args.timeout
    module = Module.read(args.module, timeout_s=timeout, expected_sha256=args.module_sha256)
    return module, tolerance, timeout


def _report(segment, args, criteria):
    record = segment.describe()
    if args.windows:
        record["windows"] = [w.describe() for w in segment.progress.windows]
    if criteria is None:
        _print(record)
        return 0
    check = criteria.check(segment.progress)
    _print({**record, "criteria": asdict(criteria), "verdict": check.describe()})
    return 0 if check.passed else 3


def _segment(args):
    program = _program(args)
    state = _state(program, args)
    budget = _settings(RunBudget, args)
    assess = any(getattr(args, field.name) is not None for field in fields(Criteria))
    criteria = _settings(Criteria, args) if assess else None
    if args.dataset is not None and args.data_limit is None:
        args.data_limit = 256 << 20
    batches = _batches(program, state, budget, args)
    module, tolerance, timeout = _target(args)
    if args.command == "verify":
        result = replay(program, state, batches, args.run, expected_sha256=args.sha256, module=module,
                        compare=tolerance, budget=budget)
    elif module is None:
        result = train(program, state, batches, Reference(), args.output,
                       budget=budget, max_shard_bytes=args.shard_bytes)
    else:
        from ..rv64 import Environment, Session
        budget.admit(program, len(batches), module=module)
        env = Environment.open(args.build or Path.cwd(), args.runtime)
        with Session(env, build_timeout_s=timeout) as session:
            executor = Native(module, session, timeout_s=timeout, compare=tolerance)
            result = train(program, state, batches, executor, args.output,
                           budget=budget, max_shard_bytes=args.shard_bytes)
    return _report(result, args, criteria)


def _output(parser, *, shards=False):
    parser.add_argument("--output", "-o", type=Path, action=_Once, required=True)
    if shards:
        parser.add_argument("--shard-bytes", type=int, default=2 << 30)


def _resume(parser):
    parser.add_argument("--state", type=Path, action=_Once, required=True,
                        help="complete initial optimizer state")
    parser.add_argument("--state-sha256", action=_Once, help="pin logical state identity")


def _stream(parser):
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--batch", action="append", type=Path, help="one batch checkpoint per attempt")
    inputs.add_argument("--raw-batch", action="append", type=Path, help="batch of raw NAME.bin files")
    inputs.add_argument("--dataset", action=_Once, type=Path, help="checkpoint of aligned examples")
    parser.add_argument("--count", type=int, action=_Once,
                        help="microbatches to consume, repeating a single input if supplied")
    parser.add_argument("--shared", action="append", default=[], help="a fixed argument of the dataset")
    parser.add_argument("--seed", type=int, action=_Once, help="enable independent seeded epoch permutations")
    parser.add_argument("--tail", action=_Once, choices=("drop", "wrap"))
    parser.add_argument("--data-limit", type=int, action=_Once, help="maximum dataset bytes")
    for item in fields(RunBudget):
        parser.add_argument("--"+item.name.replace("_", "-"), action=_Once, type=int,
                            help=f"default {item.default}")


def _analysis(parser):
    parser.add_argument("--windows", action="store_true", help="show each accepted update")
    for field in fields(Criteria):
        if field.name == "require_boundary":
            parser.add_argument("--require-boundary", default=None, action="store_true")
        else:
            kind = int if field.name in ("min_updates", "max_skips") else float
            parser.add_argument("--"+field.name.replace("_", "-"), action=_Once, type=kind)


def _native(parser, verify):
    parser.add_argument("--target", action=_Once, choices=("reference", "simx-rv64"), required=True)
    parser.add_argument("--module", type=Path, action=_Once, help="compiled training graph")
    parser.add_argument("--module-sha256", action=_Once)
    parser.add_argument("--compare", action="store_true",
                        help="re-evaluate each native call using the reference interpreter")
    parser.add_argument("--atol", type=float, action=_Once)
    parser.add_argument("--rtol", type=float, action=_Once)
    parser.add_argument("--equal-nan", action="store_true")
    parser.add_argument("--timeout", type=int, action=_Once, help="seconds per native operation")
    if not verify:
        parser.add_argument("--build", type=Path, action=_Once)
        parser.add_argument("--runtime", type=Path, action=_Once)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-train", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, callback, explanation):
        option = commands.add_parser(name, allow_abbrev=False, help=explanation)
        _source_options(option)
        option.add_argument("--recipe", type=Path, required=True, action=_Once)
        option.add_argument("--state-limit", type=int, default=256 << 20)
        option.set_defaults(func=callback)
        return option

    command("plan", _graph, "verify a recipe and show the generated state protocol")
    _output(command("emit", _graph, "write a training step in TensorIR"))
    initialize = command("init", _init, "create fresh state from initial model tensors")
    _input_options(initialize, bundle=False)
    _output(initialize, shards=True)
    _resume(command("status", _model, "check a complete optimizer checkpoint"))
    inference = command("freeze", _model, "bind learned weights and slice public inference outputs")
    _resume(inference)
    inference.add_argument("--result", action="append", help="retain this output, repeat for multiple")
    _output(inference)
    parameters = command("export", _model, "export the accepted model without optimizer slots")
    _resume(parameters)
    parameters.add_argument("--masters", action="store_true", help="export FP32 masters")
    _output(parameters, shards=True)
    difference = command("changes", _model, "measure drift between two checked states")
    _resume(difference)
    difference.add_argument("--other", required=True, type=Path, action=_Once)
    difference.add_argument("--other-sha256", action=_Once)
    difference.add_argument("--optimizer", action="store_true", help="include accumulation and method slots")
    combine = command("average", _average, "initialize a fresh state by averaging trained models")
    combine.add_argument("--state", dest="states", type=Path, action="append", required=True)
    combine.add_argument("--coefficient", action="append", type=float, help="one per state")
    combine.add_argument("--model-precision", action="store_true", help="average stored weights")
    combine.add_argument("--total-bytes", type=int, default=1 << 30)
    _output(combine, shards=True)
    for name, explanation in (("run", "execute and record a segment"),
                              ("verify", "replay a pinned segment without device access")):
        cmd = command(name, _segment, explanation)
        _resume(cmd)
        _stream(cmd)
        _native(cmd, name == "verify")
        _analysis(cmd)
        if name == "run":
            _output(cmd, shards=True)
        else:
            cmd.add_argument("--run", type=Path, action=_Once, required=True)
            cmd.add_argument("--sha256", action=_Once, required=True, help="training manifest digest")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except (ArithmeticError, OSError, ValueError, ImportError, RuntimeError) as exc:
        print(f"aigpu-train: {exc}", file=sys.stderr)
        return 1
