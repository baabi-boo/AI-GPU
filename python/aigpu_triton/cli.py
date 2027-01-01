# SPDX-License-Identifier: Apache-2.0
"""Compile block kernels from source and specialize, run or verify checked archives."""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import sys

from aigpu_cc import rv64
from aigpu_cc.bundle import publish_new
from aigpu_cc.cli import _Once, _print
from aigpu_cc.ir import dumps
from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.maps_cli import add_policy as add_map_policy, policy as map_policy
from aigpu_cc.rv64.tile_cli import add_policy, policy_options

from .archive import Archive, Recipe, specialize_file
from .capture import capture, feeds, verify
from .contracts import require
from .runtime import Reference, SimX, default_options
from .transfers import Window


def _select(args):
    return Archive.read(args.archive, expected_sha256=args.sha256).variant


def _summary(variant):
    return {
        "archive_sha256": Archive(variant).digest(),
        "kernel_key": variant.key(),
        "name": variant.source.name,
        "inputs": variant.input_names,
        "outputs": variant.output_names,
        "programs": variant.grid.size,
        "graph_nodes": len(variant.graph.nodes),
        "source_memory_effects": len(variant.effects),
        "source_dxa_requests": len(variant.transfers),
    }


def _compile(args):
    aliases = tuple(args.language_alias) if args.language_alias else ("tl",)
    variant = specialize_file(args.source, args.signature, aliases=aliases)
    Archive(variant).write(args.output)
    _print(_summary(variant))


def _inspect(args):
    variant = _select(args)
    if args.format == "summary":
        _print(_summary(variant))
    elif args.format == "ir":
        print(variant.text())
    elif args.format == "signature":
        _print(Recipe.from_compilation(variant).describe())
    elif args.format == "calls":
        require(variant.calls is not None, "kernel has no inline dependencies")
        _print(variant.calls.describe())
    elif args.format == "networks":
        calls = variant.calls
        require(calls is not None and calls.networks, "kernel has no specialized merge networks")
        _print([item.describe() for item in calls.networks])
    else:
        _print(variant.describe())


def _export(args):
    variant = _select(args)
    publish_new(args.output, dumps(variant.graph, pretty=args.pretty))
    _print(_summary(variant))


def _dxa(args):
    variant = _select(args)
    require(variant.transfers, "no static DXA block requests")
    index = integer(args.index, "block request", 0, len(variant.transfers) - 1)
    selected = Window(variant.transfers[index], args.program, args.base, args.slot, args.line_bytes)
    details = selected.describe(limit=args.limit)
    if args.point:
        details["element"] = selected.element(tuple(args.point))
    _print(details)


def _options(variant, args):
    choices = {key: getattr(args, key) for key in ("block", "mode", "max_blocks", "max_work")
               if getattr(args, key) is not None}
    return replace(default_options(variant), maps=map_policy(args), **{**choices, **policy_options(args)})


def _plan(args):
    variant = _select(args)
    plan = rv64.lower(variant.graph, _options(variant, args))
    if args.format == "registers":
        from .tuning.registers import RegisterEstimate
        _print(RegisterEstimate.inspect(plan).describe())
    else:
        _print(plan.describe())


def _reference(args):
    variant = _select(args)
    arguments = feeds(variant, args.inputs)
    result = capture(variant, arguments, args.output, launch=Reference(), shard_bytes=args.shard_bytes)
    _print(result.describe())


def _tolerance(args):
    return rv64.Tolerance(rtol=args.rtol, atol=args.atol, equal_nan=args.equal_nan)


def _simx(args):
    variant = _select(args)
    arguments = feeds(variant, args.inputs)
    options = _options(variant, args)
    tolerance = _tolerance(args)
    require(not args.require_cached or args.cache is not None, "--require-cached needs --cache")
    environment = rv64.Environment.open(args.build, args.runtime)
    with SimX(environment, cache=args.cache, build_timeout_s=args.build_timeout) as device:
        launch = device.launch(options, compare=tolerance, timeout_s=args.timeout,
                               require_cached=args.require_cached)
        result = capture(variant, arguments, args.output, launch=launch, shard_bytes=args.shard_bytes)
    _print(result.describe())


def _verify(args):
    variant = _select(args)
    arguments = feeds(variant, args.inputs)
    result = verify(variant, arguments, args.capture, target=args.target, tolerance=_tolerance(args),
                    expected_sha256=args.capture_sha256)
    if args.format == "summary":
        _print(result.describe())
        return
    require(result.profile is not None, "a reference capture has no device performance counters")
    _print(result.profile.describe() if args.format == "profile" else result.profile.trace())


def _policy(parser):
    parser.add_argument("--block", type=int, action=_Once)
    parser.add_argument("--max-blocks", type=int, action=_Once)
    parser.add_argument("--max-work", type=int, action=_Once)
    parser.add_argument("--mode", choices=[m.value for m in rv64.Mode], action=_Once)
    add_policy(parser)
    add_map_policy(parser)


def _comparison(parser):
    parser.add_argument("--rtol", type=float, default=0.0)
    parser.add_argument("--atol", type=float, default=0.0)
    parser.add_argument("--equal-nan", action="store_true")


def parser():
    root = argparse.ArgumentParser(prog="aigpu-triton", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, function, help_text, *, output=False, inputs=False):
        p = commands.add_parser(name, help=help_text, allow_abbrev=False)
        p.set_defaults(function=function)
        if name != "compile":
            p.add_argument("archive", type=Path)
            p.add_argument("--sha256", action=_Once, help="expected kernel archive digest")
        if inputs:
            p.add_argument("--inputs", type=Path, action=_Once, help="exact live input safetensors checkpoint")
        if output:
            p.add_argument("-o", "--output", type=Path, required=True, action=_Once,
                           help="new output path")
        if inputs and output:
            p.add_argument("--shard-bytes", type=int, default=2 << 30)
        return p

    build = command("compile", _compile, "specialize a kernel and its device helpers", output=True)
    build.add_argument("source", type=Path)
    build.add_argument("signature", type=Path, help="JSON grid, buffers and compile-time arguments")
    build.add_argument("--language-alias", action="append", help="language module name inside source")
    inspect = command("inspect", _inspect, "recompile and inspect an archived specialization")
    inspect.add_argument("--format", choices=("summary", "ir", "signature", "effects", "calls", "networks"),
                         default="summary")
    export = command("export", _export, "write a standalone TensorIR JSON graph", output=True)
    export.add_argument("--pretty", action="store_true")
    dxa = command("dxa", _dxa, "inspect a source block transfer and its clipped byte spans")
    dxa.add_argument("--index", type=int, default=0, help="zero-based source DXA request")
    dxa.add_argument("--program", type=int, default=0)
    dxa.add_argument("--base", type=lambda text: int(text, 0), default=0, help="argument base address")
    dxa.add_argument("--slot", type=int, default=0)
    dxa.add_argument("--line-bytes", type=int, default=64)
    dxa.add_argument("--point", nargs="+", type=int, help="logical element coordinates")
    dxa.add_argument("--limit", type=int, default=32, help="maximum displayed byte spans")
    plan = command("plan", _plan, "inspect RV64 launch, storage and DCR scheduling")
    _policy(plan)
    plan.add_argument("--format", choices=("plan", "registers"), default="plan")
    command("reference", _reference, "run the host interpreter and capture results", inputs=True, output=True)
    live = command("simx", _simx, "compile, simulate, compare and capture RV64 results",
                   output=True, inputs=True)
    _policy(live)
    _comparison(live)
    live.add_argument("--build", type=Path, required=True, action=_Once)
    live.add_argument("--runtime", type=Path, action=_Once)
    live.add_argument("--cache", type=Path, action=_Once, help="private native module cache")
    live.add_argument("--require-cached", action="store_true")
    live.add_argument("--timeout", type=int, default=120)
    live.add_argument("--build-timeout", type=int, default=120)
    replay = command("verify", _verify, "verify archived readback and safetensors outputs", inputs=True)
    replay.add_argument("capture", type=Path)
    replay.add_argument("--target", choices=("simx-rv64", "reference"), required=True, action=_Once)
    replay.add_argument("--capture-sha256", action=_Once)
    replay.add_argument("--format", choices=("summary", "profile", "trace"), default="summary")
    _comparison(replay)
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        args.function(args)
    except (rv64.DeviceError, rv64.InvocationError) as exc:
        print(f"aigpu-triton: {exc}", file=sys.stderr)
        return 2
    except rv64.Mismatch as exc:
        _print({"outcome": "mismatch", "comparisons": [check.describe() for check in exc.comparisons]})
        return 3
    except (ArithmeticError, rv64.CacheMiss, ImportError, OSError, ValueError) as exc:
        print(f"aigpu-triton: {exc}", file=sys.stderr)
        return 1
    return 0
