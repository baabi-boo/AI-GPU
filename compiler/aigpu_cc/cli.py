# SPDX-License-Identifier: Apache-2.0
"""Compile, inspect, run and verify explicit TensorIR targets."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path
import sys

from .artifacts import read_inputs, run_bundle, verify_and_load, verify_run
from .bundle import Bundle, read_file
from .codegen import DXAClient, DXAPolicy, DeviceError
from .ir import InvalidIR, format_ir, loads
from .ir.codec import MAX_DOCUMENT, encode_json, type_record
from .passes import Optimization, StoragePolicy
from .program import Options, Target
from .reference import Limits
from .shapes import Family, Rejection, ShapeArchive, ShapeTemplate


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, f"duplicate option {option_string}")
        setattr(namespace, self.dest, values)


def _print(record):
    print(encode_json(record, pretty=True).decode("ascii"), end="")


def _pairs(args):
    if (args.client is None) != (args.model is None):
        raise InvalidIR("--client and --model must be supplied together")
    return DXAClient(args.client, args.model) if args.client else None


def _parameters(cls, args, names):
    values = {name: getattr(args, name) for name in names if getattr(args, name) is not None}
    return cls(**values)


def _options(args):
    dxa_args = ("tiles_per_call", "max_calls", "max_pairs", "encoding")
    if args.target != Target.DXA and any(getattr(args, k) is not None for k in dxa_args):
        raise InvalidIR("transport options require --target dxa")
    dxa = _parameters(DXAPolicy, args, dxa_args)
    limits = _parameters(Limits, args, ("max_elements", "max_work", "max_attention_scores"))
    storage = StoragePolicy(max_bytes=args.max_bytes if args.max_bytes is not None else StoragePolicy().max_bytes,
                            reuse_inputs=not args.preserve_inputs, alias_views=not args.no_views)
    optimization = Optimization(fold_constants=not args.no_constant_folding,
                                fuse_matmul=not args.no_epilogue_fusion)
    schedules = (args.order,) if args.order else Options(Target.REFERENCE).schedules
    return Options(args.target, host_ops=tuple(args.authorize_host), dxa=dxa, limits=limits,
                   storage=storage, optimization=optimization, schedules=schedules)


def _load_graph(args):
    raw = read_file(args.graph, limit=MAX_DOCUMENT)
    if args.dim:
        dimensions = {}
        for declaration in args.dim:
            name, _, value = declaration.partition("=")
            if name in dimensions or not (value.isascii() and value.isdecimal()):
                raise InvalidIR("use one --dim NAME=VALUE per template dimension")
            dimensions[name] = int(value)
        graph = ShapeTemplate.loads(raw).specialize(dimensions)
    else:
        graph = loads(raw)
    if args.weights is not None or args.bind:
        from .frontend import bind_weights

        if args.weights is None or not args.bind:
            raise InvalidIR("provide --weights and at least one --bind")
        bindings = {}
        for declaration in args.bind:
            name, separator, key = declaration.partition("=")
            if name in bindings:
                raise InvalidIR(f"duplicate binding for {name!r}")
            bindings[name] = key if separator else name
        graph = bind_weights(graph, args.weights, bindings)
    return graph


def _compile(args):
    graph = _load_graph(args)
    options = _options(args)
    bundle = Bundle.build(graph, options)
    bundle.write(args.output)
    _print(_summary(bundle))


def _audit(args):
    template = ShapeTemplate.loads(read_file(args.template, limit=MAX_DOCUMENT))
    family = Family(template, _options(args), max_entries=1)
    outcomes = []
    count = 0
    for result in family.audit(limit=args.grid_limit):
        item = asdict(result)
        item["dimensions"] = dict(result.dimensions)
        item["accepted"] = not isinstance(result, Rejection)
        count += int(item["accepted"])
        outcomes.append(item)
    _print({
        "template_sha256": template.fingerprint(),
        "target": args.target,
        "variants": outcomes,
        "accepted": count,
        "rejected": len(outcomes) - count,
    })
    return 0 if count == len(outcomes) else 3


def _archive(args):
    template = ShapeTemplate.loads(read_file(args.template, limit=MAX_DOCUMENT))
    archive = ShapeArchive.build(args.output, template, _options(args),
                                 limit=args.grid_limit, max_bytes=args.archive_bytes)
    _print(archive.describe())


def _select(args):
    from .frontend import checkpoint_types

    archive = ShapeArchive.open(args.archive, expected_sha256=args.sha256)
    types = checkpoint_types(archive.template.witness, args.checkpoint)
    values = archive.template.match(types)
    bundle = archive.select(values)
    bundle.write(args.output)
    _print({"dimensions": values, "archive_sha256": archive.sha256, **_summary(bundle)})


def _verify_archive(args):
    archive = ShapeArchive.open(args.archive, expected_sha256=args.sha256)
    _print({**archive.describe(), "plans": [asdict(plan) for plan in archive.verify()]})


def _summary(bundle: Bundle):
    program = bundle.program
    source = bundle.source
    return {
        "name": source.name,
        "bundle_sha256": bundle.digest(),
        "target": program.options.target.value,
        "inputs": {v.name: type_record(v.type) for v in source.inputs},
        "outputs": {name: type_record(source.types[name]) for name in source.outputs},
        "operations": len(program.steps),
        "schedule": program.scheduled.strategy,
        "arena_bytes": program.scheduled.plan.nbytes,
        "dxa_commands": program.calls,
        "model_starts": program.pairs,
        "authorized_host_ops": list(program.options.host_ops),
    }


def _inspect(args):
    bundle = Bundle.read(args.bundle, expected_sha256=args.sha256)
    if args.format in ("source", "scheduled"):
        print(format_ir(bundle.source if args.format == "source" else bundle.program.graph))
    elif args.format == "plan":
        _print(bundle.program.describe())
    else:
        _print(_summary(bundle))


def _read_arguments(graph, args):
    if args.checkpoint is not None:
        from .frontend import read_checkpoint

        return read_checkpoint(graph, args.checkpoint, max_bytes=args.arena_limit)
    return read_inputs(graph, args.inputs, limit=args.arena_limit)


def _run(args):
    bundle = Bundle.read(args.bundle, expected_sha256=args.sha256)
    inputs = _read_arguments(bundle.source, args)
    client = _pairs(args)
    if (bundle.program.options.target == Target.DXA) != (client is not None):
        raise InvalidIR("only DXA bundles require --client and --model")
    if args.trace and client is None:
        raise InvalidIR("--trace requires the DXA target")
    execution = run_bundle(bundle, inputs, args.output, client=client, retain_traces=args.trace,
                           timeout_s=args.timeout, max_arena_bytes=args.arena_limit)
    result = execution.describe()
    _print({
        "output_directory": str(args.output / "outputs"),
        "program_sha256": result["program_sha256"],
        "target": result["target"],
        "outputs": result["outputs"],
        "dxa_commands": len(execution.calls),
        "model_starts": sum(c.pairs for c in execution.calls),
    })


def _verify(args):
    bundle = Bundle.read(args.bundle, expected_sha256=args.sha256)
    inputs = _read_arguments(bundle.source, args)
    _print(asdict(verify_run(bundle, inputs, args.run, max_arena_bytes=args.arena_limit)))


def _export(args):
    from .frontend import write_checkpoint

    bundle = Bundle.read(args.bundle, expected_sha256=args.sha256)
    inputs = _read_arguments(bundle.source, args)
    result, outputs = verify_and_load(bundle, inputs, args.run, max_arena_bytes=args.arena_limit)
    meta = {"bundle_sha256": result.bundle_sha256, "report_sha256": result.report_sha256}
    receipt = write_checkpoint(args.output, outputs, metadata=meta, max_shard_bytes=args.shard_bytes)
    _print({"verified": asdict(result), "payload_sha256": dict(receipt.digests),
            "shards": [s.filename for s in receipt.shards]})


def _weights(args):
    from aigpu_sdk.weights import open_weights

    with open_weights(args.path) as store:
        tensors = {}
        for name in store:
            if args.prefix is None or name.startswith(args.prefix):
                entry = asdict(store.region(name))
                if args.digests:
                    entry["sha256"] = store.sha256(name)
                tensors[name] = entry
        _print({"metadata": dict(store.metadata), "index_metadata": dict(store.index_metadata),
                "bytes": store.nbytes, "shards": list(store.shards), "tensors": tensors})


def _command_options(parser):
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--sha256", action=_Once, help="require this canonical bundle digest")


def _input_options(parser, *, bundle=True):
    if bundle:
        _command_options(parser)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--inputs", type=Path, action=_Once,
                        help="directory with one NAME.bin file per graph input")
    source.add_argument("--checkpoint", type=Path, action=_Once,
                        help="safetensors checkpoint with exactly the graph inputs")
    parser.add_argument("--arena-limit", type=int, default=256 << 20,
                        help="host arena and aggregate input byte limit")


def _source_options(compile_cmd):
    compile_cmd.add_argument("graph", type=Path)
    compile_cmd.add_argument("--weights", type=Path, action=_Once, help="parameter checkpoint")
    compile_cmd.add_argument("--bind", action="append", default=[], metavar="INPUT[=KEY]",
                             help="embed this parameter as a constant, repeat per input")
    compile_cmd.add_argument("--dim", action="append", default=[], metavar="NAME=VALUE",
                             help="compile a shape template at this dimension, repeat per symbol")


def _target_options(compile_cmd):
    compile_cmd.add_argument("--target", choices=[t.value for t in Target], required=True, action=_Once)
    compile_cmd.add_argument("--authorize-host", action="append", default=[], metavar="OP",
                             help="allow this non-product op on the DXA host, repeat per operator")
    compile_cmd.add_argument("--order", choices=("source", "depth_first", "greedy"), action=_Once)
    compile_cmd.add_argument("--no-constant-folding", action="store_true")
    compile_cmd.add_argument("--no-epilogue-fusion", action="store_true")
    compile_cmd.add_argument("--no-views", action="store_true")
    compile_cmd.add_argument("--preserve-inputs", action="store_true")
    compile_cmd.add_argument("--max-bytes", type=int, action=_Once, help="compiled arena limit")
    compile_cmd.add_argument("--max-elements", type=int, action=_Once)
    compile_cmd.add_argument("--max-work", type=int, action=_Once)
    compile_cmd.add_argument("--max-attention-scores", type=int, action=_Once)
    compile_cmd.add_argument("--encoding", choices=("stored", "fixed", "tail"), action=_Once)
    compile_cmd.add_argument("--tiles-per-call", type=int, action=_Once)
    compile_cmd.add_argument("--max-calls", type=int, action=_Once)
    compile_cmd.add_argument("--max-pairs", type=int, action=_Once)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-cc", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)
    compile_cmd = commands.add_parser("compile", allow_abbrev=False, help="compile JSON TensorIR")
    compile_cmd.set_defaults(func=_compile)
    _source_options(compile_cmd)
    compile_cmd.add_argument("--output", "-o", type=Path, required=True, action=_Once)
    _target_options(compile_cmd)

    audit = commands.add_parser("audit-shapes", allow_abbrev=False,
                                help="compile every point in a small template domain")
    audit.set_defaults(func=_audit)
    audit.add_argument("template", type=Path)
    audit.add_argument("--grid-limit", type=int, default=256)
    _target_options(audit)

    archive = commands.add_parser("compile-shapes", allow_abbrev=False,
                                  help="compile and save a complete shape grid in a new directory")
    archive.set_defaults(func=_archive)
    archive.add_argument("template", type=Path)
    archive.add_argument("--grid-limit", type=int, default=256)
    archive.add_argument("--archive-bytes", type=int, default=1 << 30)
    archive.add_argument("--output", "-o", type=Path, required=True, action=_Once)
    _target_options(archive)

    select = commands.add_parser("select", allow_abbrev=False,
                                 help="extract a checked bundle matching a checkpoint's input shapes")
    select.set_defaults(func=_select)
    select.add_argument("archive", type=Path)
    select.add_argument("--checkpoint", type=Path, required=True, action=_Once)
    select.add_argument("--sha256", action=_Once, help="pin the shape archive digest")
    select.add_argument("--output", "-o", type=Path, required=True, action=_Once)

    check = commands.add_parser("verify-shapes", allow_abbrev=False,
                                help="verify every entry in a shape archive")
    check.set_defaults(func=_verify_archive)
    check.add_argument("archive", type=Path)
    check.add_argument("--sha256", action=_Once, help="pin the shape archive digest")

    inspect = commands.add_parser("inspect", allow_abbrev=False, help="check and display a compiled bundle")
    inspect.set_defaults(func=_inspect)
    _command_options(inspect)
    inspect.add_argument("--format", choices=("summary", "source", "scheduled", "plan"), default="summary")

    run = commands.add_parser("run", allow_abbrev=False, help="execute in a new directory")
    run.set_defaults(func=_run)
    _input_options(run)
    run.add_argument("--output", "-o", type=Path, required=True, action=_Once)
    run.add_argument("--client", type=Path, action=_Once, help="trusted dxa-int8-gemm executable")
    run.add_argument("--model", type=Path, action=_Once, help="trusted paired model with build receipt")
    run.add_argument("--timeout", type=int, default=900, help="wall-clock budget in seconds")
    run.add_argument("--trace", action="store_true", help="retain raw model traces per DXA call")

    verify = commands.add_parser("verify", allow_abbrev=False,
                                 help="reconstruct a run and compare against unoptimized CPU results")
    verify.set_defaults(func=_verify)
    _input_options(verify)
    verify.add_argument("--run", type=Path, required=True, action=_Once)

    export = commands.add_parser("export", allow_abbrev=False,
                                 help="verify a run and save outputs as safetensors")
    export.set_defaults(func=_export)
    _input_options(export)
    export.add_argument("--run", type=Path, required=True, action=_Once)
    export.add_argument("--output", "-o", type=Path, required=True, action=_Once)
    export.add_argument("--shard-bytes", type=int, default=2 << 30)

    weights = commands.add_parser("weights", allow_abbrev=False, help="inspect a checkpoint")
    weights.set_defaults(func=_weights)
    weights.add_argument("path", type=Path)
    weights.add_argument("--prefix", action=_Once, help="show keys starting with this prefix")
    weights.add_argument("--digests", action="store_true", help="stream and hash selected tensors")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except DeviceError as exc:
        print(f"aigpu-cc: {exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError, ArithmeticError, ImportError) as exc:
        print(f"aigpu-cc: {exc}", file=sys.stderr)
        return 1
