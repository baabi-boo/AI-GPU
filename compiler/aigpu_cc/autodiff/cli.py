# SPDX-License-Identifier: Apache-2.0
"""Differentiate TensorIR, emit executable graphs and check symbolic derivatives."""

from __future__ import annotations

import argparse
from dataclasses import fields
from pathlib import Path
import sys

from ..artifacts import read_inputs
from ..bundle import publish_new, read_file
from ..cli import _Once, _input_options, _load_graph, _print, _read_arguments, _source_options
from ..ir import Graph, Input, InvalidIR, dumps, fingerprint, loads
from ..ir.codec import MAX_DOCUMENT, type_record
from ..ir.types import integer
from .checkpoint import Checkpoint
from .diagnostics import Budget, directions, finite_difference, pairing
from .jacobian import hessian, jacobian
from .linear import LinearMap
from .request import Policy, Request
from .reverse import Pullback


_MODES = {"grad": "scalar", "ones": "ones", "vjp": "inputs", "jvp": "inputs", "hvp": "scalar"}


def _program(args):
    options = {f.name: getattr(args, f.name) for f in fields(Policy) if getattr(args, f.name) is not None}
    source = _load_graph(args)
    request = Request(args.wrt, args.root, args.stop, _MODES[args.mode], not args.drop_forward,
                      args.allow_unused, Policy(**options))
    return Pullback(source, request)


def _summary(graph):
    return {
        "sha256": fingerprint(graph), "nodes": len(graph.nodes),
        "inputs": [{"name": item.name, "type": type_record(item.type)} for item in graph.inputs],
        "outputs": [{"name": key, "type": type_record(graph.types[key])} for key in graph.outputs],
    }


def _graph(args):
    program = _program(args)
    direct = args.mode in ("jvp", "hvp")
    report = {"mode": args.mode, "adjoint": program.describe(), "adjoint_sha256": program.digest}
    if args.phase != "joint":
        if direct:
            raise InvalidIR("select a first-order transform to split the graph")
        split = Checkpoint(program, saved=args.save,
                           max_saved_bytes=0 if args.saved_bytes is None else args.saved_bytes)
        report["split"] = split.describe()
        graph = split.forward if args.phase == "forward" else split.backward
    else:
        if args.save is not None or args.saved_bytes is not None:
            raise InvalidIR("checkpoint options need --phase forward or backward")
        if direct:
            linear = LinearMap(program)
            report["linear"] = linear.describe()
            graph = linear.graph
        else:
            graph = program.graph
    report.update(phase=args.phase, graph=_summary(graph))
    if args.command == "emit":
        publish_new(args.output, dumps(graph))
    elif args.command == "verify":
        other = loads(read_file(args.candidate, limit=MAX_DOCUMENT))
        if other != graph or fingerprint(other) != report["graph"]["sha256"]:
            raise InvalidIR("derivative program does not match requested recompilation")
        if args.sha256 is not None and args.sha256 != report["graph"]["sha256"]:
            raise InvalidIR("recompiled graph differs from pinned digest")
    _print(report)


def _vectors(specs, directory, seed, available):
    if not specs:
        if directory is not None or seed is not None:
            raise InvalidIR("the selected mode does not take direction inputs")
        return {}
    if sum(s.nbytes for s in specs.values()) > available:
        raise InvalidIR("direction inputs exceed remaining input read budget")
    if seed is not None:
        return directions(specs, seed=seed)
    if directory is None:
        raise InvalidIR("provide --vectors or --random-seed for the derivative port values")
    graph = Graph("directions", tuple(Input(k, v) for k, v in specs.items()), (), (), tuple(specs))
    return read_inputs(graph, directory, limit=available)


def _stage(args):
    from ..frontend import write_checkpoint

    program = _program(args)
    inputs = _read_arguments(program.source, args)
    direct = args.mode in ("jvp", "hvp")
    executable = LinearMap(program) if direct else program
    specs = executable.direction_types if direct else program.seed_types
    room = args.arena_limit-sum(t.type.nbytes for t in inputs.values())
    vectors = _vectors(specs, args.vectors, args.random_seed, room)
    feed = executable.feed(inputs, vectors)
    if not feed:
        raise InvalidIR("no input ports to export")
    digest = fingerprint(executable.graph)
    receipt = write_checkpoint(args.output, feed, metadata={"graph_sha256": digest})
    _print({"graph_sha256": digest, "mode": args.mode, "payload_sha256": dict(receipt.digests),
            "shards": [item.filename for item in receipt.shards]})


def _budget(args):
    return Budget(args.probe_elements, args.evaluations, args.probe_work)


def _check(args):
    program = _program(args)
    budget = _budget(args)
    integer(args.seed, "probe seed", 0, (1 << 64)-2)
    n = sum(t.numel for t in (*program.gradient_types.values(), *program.seed_types.values()))
    if n > budget.max_elements:
        raise InvalidIR("direction inputs exceed probe element budget")
    args_in = _read_arguments(program.source, args)
    tangents = directions(program.gradient_types, seed=args.seed)
    seeds = directions(program.seed_types, seed=args.seed+1)
    report = [finite_difference(program, args_in, tangents, seeds, atol=args.atol, rtol=args.rtol,
                                step=args.step, budget=budget)]
    if args.mode == "vjp":
        report.append(pairing(program, args_in, tangents, seeds, atol=args.atol,
                              rtol=args.rtol, budget=budget))
    _print({"adjoint_sha256": program.digest, "seed": args.seed, "step": args.step,
            "checks": [r.describe() for r in report]})
    return 0 if all(c.passed for c in report) else 3


def _matrix(args):
    program = _program(args)
    budget = _budget(args)
    inputs = _read_arguments(program.source, args)
    if args.mode == "grad":
        if args.strategy != "auto":
            raise InvalidIR("select --mode vjp to specify a Jacobian strategy")
        result = hessian(program, inputs, budget=budget)
    else:
        result = jacobian(program, inputs, strategy=args.strategy, budget=budget)
    if args.output is not None:
        publish_new(args.output, result.values.data)
    _print({"adjoint_sha256": program.digest, "matrix": result.describe()})


def _transform(cmd, modes):
    _source_options(cmd)
    cmd.add_argument("--mode", choices=tuple(modes), required=True, action=_Once)
    cmd.add_argument("--wrt", action="append", required=True, help="one target per occurrence")
    cmd.add_argument("--root", action="append", default=[], help="one output or hidden root per occurrence")
    cmd.add_argument("--stop", action="append", default=[], help="detach this definition")
    cmd.add_argument("--drop-forward", action="store_true")
    cmd.add_argument("--allow-unused", action="store_true")
    cmd.add_argument("--accumulation", choices=("linear", "pairwise"), action=_Once)
    cmd.add_argument("--low-precision-products", action="store_true")
    for name in ("max_nodes", "max_uses", "max_elements", "max_work", "max_scores", "max_pool_taps"):
        cmd.add_argument("--"+name.replace("_", "-"), type=int, action=_Once)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-ad", description=__doc__, allow_abbrev=False)
    sub = root.add_subparsers(required=True, dest="command")

    def command(name, function, help_text, *, modes=_MODES, probe=False):
        cmd = sub.add_parser(name, help=help_text, allow_abbrev=False)
        cmd.set_defaults(func=function)
        _transform(cmd, modes)
        if probe:
            _input_options(cmd, bundle=False)
            cmd.add_argument("--probe-elements", type=int, default=Budget().max_elements)
            cmd.add_argument("--probe-work", type=int, default=Budget().max_work,
                             help="aggregate reference work per diagnostic")
            cmd.add_argument("--evaluations", type=int, default=Budget().max_evaluations,
                             help="evaluation limit per diagnostic")
        return cmd

    plan = command("plan", _graph, "inspect the reverse activity and selected graph signature")
    emit = command("emit", _graph, "write one compilable TensorIR graph without replacement")
    emit.add_argument("--output", "-o", type=Path, required=True, action=_Once)
    verify = command("verify", _graph, "rebuild and check all definitions in a derivative graph")
    verify.add_argument("--candidate", type=Path, required=True, action=_Once)
    verify.add_argument("--sha256", action=_Once, help="pin the canonical graph digest")
    for cmd in plan, emit, verify:
        cmd.add_argument("--phase", choices=("joint", "forward", "backward"), default="joint")
        checkpoint = cmd.add_mutually_exclusive_group()
        checkpoint.add_argument("--save", action="append", help="retain this shared activation")
        checkpoint.add_argument("--saved-bytes", type=int, action=_Once,
                                help="additional checkpoint bytes for automatic planning")
    stage = command("stage", _stage, "write the joint graph's complete inputs as safetensors")
    _input_options(stage, bundle=False)
    source = stage.add_mutually_exclusive_group()
    source.add_argument("--vectors", type=Path, action=_Once,
                        help="FP32 NAME.bin files keyed by original source names")
    source.add_argument("--random-seed", type=int, action=_Once,
                        help="form a reproducible sign vector for each derivative input")
    stage.add_argument("--output", "-o", type=Path, required=True, action=_Once)
    check = command("check", _check, "finite-difference probe and optional transposition check",
                    modes=("grad", "ones", "vjp"), probe=True)
    check.add_argument("--seed", type=int, default=0)
    check.add_argument("--step", type=float, default=1./512)
    check.add_argument("--atol", type=float, default=2.e-4)
    check.add_argument("--rtol", type=float, default=2.e-3)
    matrix = command("matrix", _matrix, "assemble a small Jacobian (vjp) or Hessian (grad)",
                     modes=("grad", "vjp"), probe=True)
    matrix.add_argument("--strategy", choices=("auto", "rows", "columns"), default="auto")
    matrix.add_argument("--output", "-o", type=Path, action=_Once, help="raw row-major little-endian FP32")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except (ArithmeticError, OSError, ValueError, ImportError) as exc:
        print(f"aigpu-ad: {exc}", file=sys.stderr)
        return 1
