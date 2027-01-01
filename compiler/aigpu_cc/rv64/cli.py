# SPDX-License-Identifier: Apache-2.0
"""Compile and supervise RV64 compute tile modules using Vortex and SimX."""

from __future__ import annotations

import argparse
from functools import lru_cache
from pathlib import Path
import sys

from ..bundle import publish_new
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments, _source_options
from ..ir import InvalidIR, format_ir
from ..ir.codec import type_record
from ..passes import Optimization, StoragePolicy
from ..reference import Limits
from ..simt.replay import ReplayLimits
from .artifact import Module, compile_native
from .build import Environment
from .cache import Cache, CacheMiss
from .compare import Mismatch, Tolerance
from .flash_cli import add_diagnostics as add_flash, add_limits as add_flash_limits
from .flash_cli import assembly as flash_listing, limits as flash_limits
from .flash_verify import verify_flash_run, verify_scheduled_run
from .maps_cli import add_diagnostics as add_maps, add_policy as add_map_policy
from .maps_cli import assembly as map_listing, policy as map_policy
from .fold_cli import add_diagnostics as add_folds, add_policy as add_fold_policy
from .fold_cli import assembly as fold_listing, policy as fold_policy
from .scan_cli import add_diagnostics as add_scans, add_policy as add_scan_policy
from .scan_cli import assembly as scan_listing, policy as scan_policy
from .mx_cli import add_diagnostics as add_mx, add_limits as mx_limits, assembly as mx_listing
from .mx_verify import verify_mx_run, verify_tfr_run
from .moe_cli import add_diagnostics as add_experts, assembly as expert_listing
from .norm_cli import add_diagnostics as add_norm, assembly as norm_listing
from .plan import MAX_ARENA, PROFILE, TARGET, Mode, Options, lower
from .process import InvocationError
from .profile import Profile
from .result import read_run, verify_run
from .runtime import DeviceError, Session
from .source import emit_source
from .conv_cli import add_diagnostics as add_conv, assembly as conv_listing
from .sparse_cli import add_diagnostics as add_sparse, assembly as sparse_listing
from .tile_cli import add_diagnostics, add_policy, assembly, policy_options
from .tune_cli import add_commands as add_tuning
from .wgmma_cli import add_diagnostics as add_group, assembly as group_listing
from .wmma_cli import add_diagnostics as add_wmma, assembly as matrix_listing


def _summary(module: Module) -> dict:
    plan = module.plan
    graph = plan.source
    return {
        "module_sha256": module.digest(),
        "identity_sha256": module.identity.digest(),
        "image_sha256": module.image.vxbin_sha256,
        "name": graph.name,
        "target": TARGET,
        "profile": PROFILE,
        "mode": plan.options.mode.value,
        "stages": len(plan.stages),
        "cooperative_products": sum(s.tile is not None for s in plan.stages),
        "online_attention": sum(s.flash is not None for s in plan.stages),
        "normalizations": sum(s.norm is not None for s in plan.stages),
        "expert_layers": sum(s.moe is not None for s in plan.stages),
        "butterfly_instruction_sites": sum(len(i.butterfly_sites) for i in module.inventories),
        "wmma_products": sum(s.wmma is not None for s in plan.stages),
        "wgmma_products": sum(s.wgmma is not None for s in plan.stages),
        "mx_products": sum(s.mx is not None for s in plan.stages),
        "mx_load_sites": sum(len(i.scale_sites) for i in module.inventories),
        "sparse_products": sum(s.sparse is not None for s in plan.stages),
        "implicit_convolutions": sum(s.conv is not None for s in plan.stages),
        "scalar_maps": sum(s.maps is not None for s in plan.stages),
        "cooperative_reductions": sum(s.fold is not None for s in plan.stages),
        "cooperative_scans": sum(s.scan is not None for s in plan.stages),
        "scan_shuffle_sites": sum(len(i.scan_sites) for i in module.inventories),
        "scalar_spill_traffic": sum(s.maps.local_traffic for s in plan.stages if s.maps),
        "selector_load_sites": sum(len(i.selector_sites) for i in module.inventories),
        "wmma_instruction_sites": sum(dict(i.mix).get("wmma", 0) for i in module.inventories),
        "wgmma_instruction_sites": sum(dict(i.mix).get("wgmma", 0) for i in module.inventories),
        "dxa_instruction_sites": sum(len(i.dxa_sites) for i in module.inventories),
        "dxa_register_writes": sum(len(s.dxa.words) for s in plan.stages if s.dxa is not None),
        "maximum_local_bytes": max(s.local_bytes for s in plan.stages),
        "batches": len(plan.batches),
        "arena_bytes": plan.scheduled.plan.nbytes,
        "entry_instructions": sum(s.instructions for s in module.inventories),
        "inputs": {arg.name: type_record(arg.type) for arg in graph.inputs},
        "outputs": {name: type_record(graph.types[name]) for name in graph.outputs},
    }


def _select(args) -> Module:
    return Module.read(args.module, expected_sha256=args.sha256)


def _environment(args) -> Environment:
    return Environment.open(args.build, args.runtime)


def _options(args) -> Options:
    extra = {k: getattr(args, k) for k in ("mode", "block", "max_blocks", "max_work")
             if getattr(args, k) is not None}
    if args.order:
        extra["schedules"] = (args.order,)
    extra.update(policy_options(args))
    extra["maps"] = map_policy(args)
    extra["fold"] = fold_policy(args)
    extra["scan"] = scan_policy(args)
    storage = StoragePolicy(
        max_bytes=args.max_bytes if args.max_bytes is not None else MAX_ARENA,
        alias_views=not args.no_views,
        reuse_inputs=not args.preserve_inputs,
    )
    optimization = Optimization(fold_constants=not args.no_constant_folding,
                                fuse_matmul=not args.no_epilogue_fusion)
    return Options(optimization=optimization, storage=storage, **extra)


def _compile(args):
    graph = _load_graph(args)
    environment = _environment(args)
    options = _options(args)
    details = {}
    if args.cache is not None:
        cache = Cache(args.cache, environment)
        built = cache.compile(graph, options, timeout_s=args.timeout, require_cached=args.require_cached)
        module = built.module
        details = {"cache_key": built.entry.key, "cache_hit": built.hit}
    else:
        if args.require_cached:
            raise InvalidIR("--require-cached needs --cache")
        module = compile_native(graph, environment, options, timeout_s=args.timeout)
    module.write(args.output)
    _print({**_summary(module), **details})


def _plan(args):
    _print(lower(_load_graph(args), _options(args)).describe())


def _emit(args):
    source = emit_source(lower(_load_graph(args), _options(args)))
    publish_new(args.output, source)


def _inspect(args):
    module = _select(args)
    if args.format == "summary":
        _print(_summary(module))
    elif args.format == "scheduled":
        print(format_ir(module.plan.graph))
    elif args.format == "manifest":
        _print(module.describe())
    elif args.format == "plan":
        _print(module.plan.describe())
    elif args.format == "tile-ir":
        print(assembly(module.plan))
    elif args.format == "simt-ir":
        print(matrix_listing(module.plan))
    elif args.format == "mx-ir":
        print(mx_listing(module.plan))
    elif args.format == "sparse-ir":
        print(sparse_listing(module.plan))
    elif args.format == "conv-ir":
        print(conv_listing(module.plan))
    elif args.format == "map-ir":
        print(map_listing(module.plan))
    elif args.format == "fold-ir":
        print(fold_listing(module.plan))
    elif args.format == "scan-ir":
        print(scan_listing(module.plan))
    elif args.format == "wgmma-ir":
        print(group_listing(module.plan))
    elif args.format == "flash-ir":
        print(flash_listing(module.plan))
    elif args.format == "norm-ir":
        print(norm_listing(module.plan))
    elif args.format == "expert-ir":
        print(expert_listing(module.plan))
    else:
        _print([entry.describe() for entry in module.inventories])


def _run(args):
    module = _select(args)
    inputs = _read_arguments(module.plan.source, args)
    if module.plan.scheduled.plan.nbytes > args.arena_limit:
        raise InvalidIR("compiled arena exceeds the requested host limit")
    with Session(_environment(args), build_timeout_s=args.build_timeout) as session:
        result = session.run(module, inputs, args.output, timeout_s=args.timeout)
    content = result.describe()["content"]
    _print({
        "target": content["target"],
        "outcome": content["outcome"],
        "run_sha256": result.digest(),
        "module_sha256": module.digest(),
        "progress": content["progress"],
        "outputs": content["outputs"],
        "simx_sum_minstret": content["metrics"]["sum_minstret"],
        "simx_max_core_mcycle": content["metrics"]["max_core_mcycle"],
    })


def _replay(args):
    module = _select(args)
    if module.plan.scheduled.plan.nbytes > args.arena_limit:
        raise InvalidIR("compiled arena exceeds the requested host limit")
    inputs = _read_arguments(module.plan.source, args)
    if args.command == "profile":
        result = read_run(module, inputs, args.run, expected_sha256=args.run_sha256)
        profile = Profile(module, result)
        _print(profile.trace() if args.trace else profile.describe())
        return
    limits = Limits(max_elements=args.max_elements, max_work=args.max_work,
                    max_attention_scores=getattr(args, "max_attention_scores", Limits().max_attention_scores))
    if args.command == "verify-mx":
        replay_limits = ReplayLimits(args.matrix_limit, args.output_limit)
        verified = verify_mx_run(module, inputs, args.run, expected_sha256=args.run_sha256,
                                 limits=limits, replay_limits=replay_limits)
        _print(verified.describe())
        return
    tolerance = Tolerance(rtol=args.rtol, atol=args.atol, equal_nan=args.equal_nan)
    if args.command in ("verify-flash", "verify-scheduled"):
        matrices = ReplayLimits(args.matrix_limit, args.output_limit)
        verify = verify_flash_run if args.command == "verify-flash" else verify_scheduled_run
        verified = verify(module, inputs, args.run, expected_sha256=args.run_sha256,
                          limits=limits, online_limits=flash_limits(args),
                          matrix_limits=matrices, tolerance=tolerance)
        _print(verified.describe())
        return
    if args.command == "verify-tfr":
        replay_limits = ReplayLimits(args.matrix_limit, args.output_limit)
        verified = verify_tfr_run(module, inputs, args.run, expected_sha256=args.run_sha256,
                                  limits=limits, replay_limits=replay_limits, tolerance=tolerance)
        _print(verified.describe())
        return
    verification = verify_run(module, inputs, args.run, expected_sha256=args.run_sha256,
                              tolerance=tolerance, limits=limits)
    record = verification.describe()
    if args.command == "export":
        from ..frontend import write_checkpoint

        receipt = write_checkpoint(args.output, verification.result.outputs,
                                   metadata={"module_sha256": module.digest(),
                                             "run_sha256": verification.result.digest()},
                                   max_shard_bytes=args.shard_bytes)
        record["payload_sha256"] = dict(receipt.digests)
        record["shards"] = [s.filename for s in receipt.shards]
    _print(record)


def _build(parser):
    parser.add_argument("--build", type=Path, required=True, action=_Once,
                        help="configured application build root")
    parser.add_argument("--runtime", type=Path, action=_Once,
                        help="matching read-only SimX runtime build root (default --build)")
    parser.add_argument("--timeout", type=int, default=120, help="external process budget in seconds")


def _output(parser):
    parser.add_argument("-o", "--output", type=Path, required=True, action=_Once,
                        help="new output path")


def _module(parser):
    parser.add_argument("module", type=Path)
    parser.add_argument("--sha256", action=_Once, help="require this module digest")


def _source(parser):
    _source_options(parser)
    parser.add_argument("--mode", action=_Once, choices=[m.value for m in Mode])
    parser.add_argument("--block", type=int, action=_Once, help="threads per CTA")
    parser.add_argument("--max-blocks", type=int, action=_Once, help="grid cap per launch")
    parser.add_argument("--max-work", type=int, action=_Once, help="estimated scalar work cap")
    parser.add_argument("--max-bytes", type=int, action=_Once, help="arena byte cap")
    parser.add_argument("--order", action=_Once, choices=("source", "greedy", "depth_first"))
    parser.add_argument("--no-views", action="store_true")
    parser.add_argument("--no-constant-folding", action="store_true")
    parser.add_argument("--no-epilogue-fusion", action="store_true")
    parser.add_argument("--preserve-inputs", action="store_true")
    add_policy(parser)
    add_map_policy(parser)
    add_fold_policy(parser)
    add_scan_policy(parser)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="aigpu-cc-rv64", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, function, help_text):
        parser = commands.add_parser(name, allow_abbrev=False, help=help_text)
        parser.set_defaults(func=function)
        return parser

    plan = command("plan", _plan, "show the launch plan for JSON TensorIR")
    _source(plan)
    tile = command("tiles", None, "inspect cooperative tile programs before native code generation")
    add_diagnostics(tile, _source, _options)
    matrix = command("wmma", None, "inspect dense Vortex matrix programs and register routing")
    add_wmma(matrix, _source, _options)
    scaled = command("mx", None, "inspect scaled TFR metadata, memory and arithmetic")
    add_mx(scaled, _source, _options)
    sparse = command("sparse", None, "convert, trace and replay native two-of-four matrix programs")
    add_sparse(sparse, _source, _options)
    convolution = command("conv", None, "trace implicit forward and gradient convolution")
    add_conv(convolution, _source, _options)
    maps = command("maps", None, "select, allocate and replay FP32 pointwise register kernels")
    add_maps(maps, _source, _options)
    folds = command("fold", None, "schedule and calibrate cooperative row reductions")
    add_folds(folds, _source, _options)
    scans = command("scan", None, "inspect cumulative and segmented prefix schedules")
    add_scans(scans, _source, _options)
    group = command("wgmma", None, "inspect descriptor-driven WGMMA products")
    add_group(group, _source, _options)
    online = command("flash", None, "inspect grouped-query online attention")
    add_flash(online, _source, _options)
    rows = command("norm", None, "inspect fused row normalization and quantization")
    add_norm(rows, _source, _options)
    experts = command("moe", None, "inspect routed expert layers and compact weight banks")
    add_experts(experts, _source, _options)
    add_tuning(command, _source, _options, _build, _output)
    emit = command("emit", _emit, "emit a Vortex C++ translation unit")
    _source(emit)
    _output(emit)
    build = command("compile", _compile, "compile and archive a native module")
    _source(build)
    _build(build)
    _output(build)
    build.add_argument("--cache", type=Path, action=_Once, help="private native module cache directory")
    build.add_argument("--require-cached", action="store_true", help="accept only a cached module")
    inspect = command("inspect", _inspect, "validate and display a module")
    _module(inspect)
    inspect.add_argument("--format", choices=("summary", "scheduled", "manifest", "plan", "inventory",
                                              "tile-ir", "simt-ir", "mx-ir", "wgmma-ir", "flash-ir", "norm-ir",
                                              "expert-ir", "sparse-ir", "conv-ir", "map-ir", "fold-ir", "scan-ir"),
                         default="summary")
    run = command("run", _run, "run trusted code against a matching SimX runtime")
    _module(run)
    _input_options(run, bundle=False)
    _build(run)
    _output(run)
    run.add_argument("--build-timeout", type=int, default=120, help="host launcher build budget")
    for name, help_text in (
        ("verify", "check protocol records and compare with independent CPU evaluation"),
        ("verify-mx", "check a run and compare exact outputs with a scheduled TFR replay"),
        ("verify-tfr", "check dense WGMMA, sparse WMMA, implicit convolution and scaled MX stages"),
        ("verify-flash", "compare a run with online attention and TFR projection replay"),
        ("verify-scheduled", "check register, fold, scan, expert, normalization, attention and TFR schedules"),
        ("export", "verify and export checked output tensors to safetensors"),
        ("profile", "correlate submission events with counters and static inventory"),
    ):
        replay = command(name, _replay, help_text)
        _module(replay)
        _input_options(replay, bundle=False)
        replay.add_argument("--run", required=True, type=Path, action=_Once)
        replay.add_argument("--run-sha256", action=_Once, help="require this run digest")
        if name == "profile":
            replay.add_argument("--trace", action="store_true", help="Chrome trace on the host clock")
            continue
        if name in ("verify-mx", "verify-tfr", "verify-flash", "verify-scheduled"):
            mx_limits(replay)
        if name != "verify-mx":
            replay.add_argument("--rtol", type=float, default=0)
            replay.add_argument("--atol", type=float, default=0)
            replay.add_argument("--equal-nan", action="store_true")
        replay.add_argument("--max-elements", type=int, default=Limits().max_elements)
        replay.add_argument("--max-work", type=int, default=Limits().max_work)
        if name in ("verify-flash", "verify-scheduled"):
            add_flash_limits(replay)
        if name != "verify-flash":
            replay.add_argument("--max-attention-scores", type=int, default=Limits().max_attention_scores)
        if name == "export":
            _output(replay)
            replay.add_argument("--shard-bytes", type=int, default=2 << 30)
    return root


@lru_cache(maxsize=1)
def _commands():
    """Reuse the option grammar for in-process callers. Each parse owns a fresh namespace."""
    return parser()


def main(argv=None):
    args = _commands().parse_args(argv)
    try:
        args.func(args)
    except (DeviceError, InvocationError) as exc:
        print(f"aigpu-cc-rv64: {exc}", file=sys.stderr)
        return 2
    except Mismatch as exc:
        _print({"outcome": "mismatch", "comparisons": [c.describe() for c in exc.comparisons]})
        return 3
    except (ArithmeticError, CacheMiss, ImportError, OSError, ValueError) as exc:
        print(f"aigpu-cc-rv64: {exc}", file=sys.stderr)
        return 1
    return 0
