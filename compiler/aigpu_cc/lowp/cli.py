# SPDX-License-Identifier: Apache-2.0
"""Convert named weights, allocate precision and lower explicitly selected TensorIR products."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
import sys

from aigpu_sdk.weights import WeightLimits, open_weights

from ..bundle import publish_new, read_file
from ..cli import _Once, _print
from ..frontend import read_checkpoint, write_checkpoint
from ..ir import InvalidIR, Tensor, loads
from ..ir.codec import MAX_DOCUMENT, decode_json, encode_json
from ..ir.types import MAX_ADDRESS, check_name, integer
from ..reference import Limits
from .balance import Limits as FrontierLimits, Sweep, sweep
from .calibration import Search
from .checkpoint import Archive, convert
from .deployment import Deployment, Recipe
from .drift import Thresholds, assess
from .formats import Format
from .manifest import Budget, MAX_CATALOG, Plan, Request
from .qualification import Batch, Bounds, Gates, qualify
from .quality import compare, distribution
from .selection import Variant, compare as compare_variants


def _budget(args):
    return Budget(**{
        name: getattr(args, name) for name in Budget.__slots__
        if getattr(args, name, None) is not None
    })


def _source(path, budget):
    return open_weights(path, limits=WeightLimits(max_read=budget.chunk_bytes))


def _requests(path: Path, kind):
    rows = decode_json(read_file(path, limit=MAX_CATALOG), limit=MAX_CATALOG)
    if type(rows) is not list or not rows:
        raise InvalidIR("expected a nonempty request array")
    return tuple(kind.parse(item) for item in rows)


def _formats(_):
    _print([kind.describe() for kind in Format])


def _plan(args):
    budget = _budget(args)
    with _source(args.source, budget) as source:
        plan = Plan.build(source, _requests(args.requests, Request), budget=budget)
        _print(plan.describe())


def _convert(args):
    budget = _budget(args)
    with _source(args.source, budget) as source:
        receipt = convert(source, args.output, _requests(args.requests, Request), budget=budget,
                          expected_catalog_sha256=args.expected_catalog)
        _print(receipt.describe())


def _balance(args):
    budget = _budget(args)
    limits = FrontierLimits(**{k: getattr(args, k) for k in FrontierLimits.__slots__
                               if getattr(args, k) is not None})
    with _source(args.source, budget) as source:
        frontier = sweep(source, _requests(args.requests, Sweep), budget=budget,
                         limits=limits, search=Search(args.metric, args.radius))
        result = frontier.describe()
        selected = frontier.choose(args.capacity)
        result["selected"] = selected.describe()
        if args.output is not None:
            publish_new(args.output, encode_json(result["selected"]["requests"], pretty=True))
        if args.convert is not None:
            receipt = selected.apply(source, args.convert, budget=budget)
            result["converted"] = receipt.describe()
        _print(result)


def _inspect(args):
    with Archive(args.directory, expected_sha256=args.sha256) as archive:
        catalog = archive.catalog
        _print({"catalog_sha256": catalog.digest(), **catalog.describe()})


def _verify(args):
    budget = _budget(args)
    with Archive(args.directory, budget=budget, expected_sha256=args.sha256) as archive:
        if args.source is None:
            if args.max_work is not None:
                raise InvalidIR("--max-work requires --source")
            _print(archive.verify())
        else:
            with _source(args.source, budget) as source:
                _print(archive.verify(source=source))


def _unpack(args):
    with Archive(args.directory, budget=_budget(args), expected_sha256=args.sha256) as archive:
        result = archive.unpack(args.output)
        _print({"directory": str(result.path), "catalog_sha256": archive.catalog.digest(),
                "tensors": dict(result.digests)})


def _sample(args):
    with Archive(args.directory, budget=_budget(args), expected_sha256=args.sha256) as archive:
        packed = archive.load(args.name, max_bytes=args.read_bytes)
        location = packed.blocks.locate(args.index)
        value = packed.sample(args.index)
        _print({"item": args.index, "location": asdict(location), "sample": asdict(value)})


def _quality(args):
    with Archive(args.directory, budget=_budget(args), expected_sha256=args.sha256) as archive:
        entry = archive.catalog[args.name]
        size = entry.matrix.blocks.nbytes
        if args.source is not None:
            size += entry.matrix.source.nbytes
        if size > integer(args.read_bytes, "read bytes", 1, MAX_ADDRESS):
            raise InvalidIR("quality comparison exceeds read budget")
        packed = archive.load(args.name, max_bytes=args.read_bytes)
        if args.source is None:
            _print(distribution(packed).describe())
        else:
            with open_weights(args.source) as store:
                entry.matrix.verify_source(store)
                source = Tensor(entry.matrix.source, store.raw(args.name))
                if source.digest() != entry.source_sha256:
                    raise InvalidIR("measurement source digest mismatch")
                _print(compare(source, packed).describe())


def _optional_archive(stack: ExitStack, args):
    if args.packed is None:
        if args.catalog_sha256 is not None or args.chunk_bytes is not None:
            raise InvalidIR("checkpoint options need --packed")
        return None
    return stack.enter_context(Archive(args.packed, expected_sha256=args.catalog_sha256, budget=_budget(args)))


def _rewrite(args):
    graph = loads(read_file(args.graph, limit=MAX_DOCUMENT))
    recipe = Recipe.parse(decode_json(read_file(args.recipe, limit=MAX_CATALOG)))
    with ExitStack() as stack:
        archive = _optional_archive(stack, args)
        result = Deployment.build(graph, recipe, archive=archive)
        result.write(args.output)
        _print({"deployment_sha256": result.digest(), **result.describe()})


def _deployment(args, archive):
    return Deployment.read(args.directory, archive=archive, expected_sha256=args.sha256,
                           max_packed_bytes=args.packed_bytes, max_calibration_work=args.calibration_work)


def _check(args):
    with ExitStack() as stack:
        archive = _optional_archive(stack, args)
        result = _deployment(args, archive)
        info = {"deployment_sha256": result.digest(), **result.describe()}
        if archive is not None:
            info["archive_verification"] = archive.verify()
        _print(info)


def _assemble(args):
    with ExitStack() as stack:
        archive = _optional_archive(stack, args)
        deployment = _deployment(args, archive)
        values = deployment.read_inputs(args.inputs, archive=archive, max_bytes=args.read_bytes)
        if not values:
            raise InvalidIR("rewritten program has no runtime arguments")
        receipt = write_checkpoint(args.output, values, metadata={"deployment_sha256": deployment.digest()})
        _print({"directory": str(receipt.path), "input_digests": dict(receipt.digests)})


def _assess(args):
    with ExitStack() as stack:
        archive = _optional_archive(stack, args)
        deployment = _deployment(args, archive)
        if args.inputs is None:
            if deployment.source.inputs:
                raise InvalidIR("use --inputs for a complete baseline checkpoint")
            if args.read_bytes is not None:
                raise InvalidIR("--read-bytes requires --inputs in assess")
            baseline = {}
        else:
            read_bytes = 256 << 20 if args.read_bytes is None else integer(args.read_bytes, "read bytes", 1, MAX_ADDRESS)
            baseline = read_checkpoint(deployment.source, args.inputs, max_bytes=read_bytes)
        policy = Thresholds(args.max_abs, args.max_relative_l2, args.min_cosine)
        result = assess(deployment.change, baseline, policy=policy, taps=args.taps,
                        limits=Limits(max_elements=args.elements, max_work=args.work),
                        max_results_bytes=args.results_bytes,
                        archive=archive if deployment.change.external else None)
        _print({"deployment_sha256": deployment.digest(), **result.describe()})
        return 0 if result.accepted else 3


def _named(values, role, *, bare=False):
    result = {}
    for item in values or ():
        name, sep, path = item.partition("=")
        check_name(name, role)
        if (not sep and not bare) or (sep and not path):
            raise InvalidIR(f"expected NAME=PATH for {role}")
        if name in result:
            raise InvalidIR(f"duplicate {role} {name}")
        result[name] = Path(path) if sep else None
    return result


def _suite(args):
    inputs = _named(args.batch, "batch", bare=True)
    labels = _named(args.labels, "labels")
    if set(labels) - set(inputs):
        raise InvalidIR("labels require a matching batch")
    batches = tuple(Batch(name, path, labels.get(name)) for name, path in inputs.items())
    gates = Gates()
    if args.gates is not None:
        gates = Gates.parse(decode_json(read_file(args.gates, limit=1 << 20)))
    reference = Limits(max_elements=args.elements, max_work=args.work)
    overrides = {name: getattr(args, name) for name in Bounds.__slots__[1:] if getattr(args, name) is not None}
    return batches, gates, Bounds(reference, **overrides)


def _qualify(args):
    batches, gates, bounds = _suite(args)
    if args.evidence_sha256 is not None and args.check is None:
        raise InvalidIR("--evidence-sha256 requires --check")
    with ExitStack() as stack:
        archive = _optional_archive(stack, args)
        deployment = _deployment(args, archive)
        evidence = qualify(deployment, batches, gates=gates, bounds=bounds, archive=archive)
        if args.output is not None:
            evidence.write(args.output)
        if args.check is not None:
            evidence.check(args.check, expected_sha256=args.evidence_sha256)
        _print({"evidence_sha256": evidence.digest(), **evidence.describe()})
        return 0 if evidence.accepted else 3


def _compare(args):
    batches, gates, bounds = _suite(args)
    variants = _named(args.variant, "variant")
    archives = _named(args.weights, "weights")
    if set(archives)-set(variants):
        raise InvalidIR("packed weights require a matching variant")
    if not archives and args.chunk_bytes is not None:
        raise InvalidIR("--chunk-bytes requires --weights")
    if len(variants) > 64:
        raise InvalidIR("too many variants")
    if args.capacity is not None:
        integer(args.capacity, "packed operand capacity", 1, MAX_ADDRESS)
    with ExitStack() as stack:
        entries = []
        shared = {}
        for name, path in variants.items():
            key = archives.get(name)
            if key is not None and key not in shared:
                shared[key] = stack.enter_context(Archive(key, budget=_budget(args)))
            archive = shared.get(key)
            deployment = Deployment.read(path, archive=archive, max_packed_bytes=args.packed_bytes,
                                         max_calibration_work=args.calibration_work)
            entries.append(Variant(name, deployment, archive))
        comparison = compare_variants(entries, batches, gates=gates, bounds=bounds)
        report = comparison.describe()
        capacity = args.capacity or MAX_ADDRESS
        report.update(capacity=capacity, criterion=args.criterion, selection=None)
        if any(t.nbytes <= capacity for t in comparison.frontier):
            selected = comparison.choose(capacity=capacity, criterion=args.criterion)
            report["selection"] = selected.describe()
            if args.output is not None:
                selected.evidence.write(args.output)
        _print(report)
        return 0 if report["selection"] else 3


def _capacity(parser, *names):
    for name in names:
        parser.add_argument("--" + name.replace("_", "-"), type=int, action=_Once)


def _output(parser, *, required=True):
    parser.add_argument("-o", "--output", type=Path, action=_Once, required=required)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-lowp", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def action(name, fn, help):
        sub = commands.add_parser(name, help=help, allow_abbrev=False)
        sub.set_defaults(func=fn)
        return sub

    action("formats", _formats, "inspect supported element and scale encodings")

    def conversion(name, fn, help):
        sub = action(name, fn, help)
        sub.add_argument("source", type=Path)
        sub.add_argument("requests", type=Path)
        _capacity(sub, *Budget.__slots__)
        return sub

    conversion("plan", _plan, "plan conversion using headers only")
    packing = conversion("convert", _convert, "convert to a new packed checkpoint")
    packing.add_argument("--expected-catalog", action=_Once)
    _output(packing)
    balance = conversion("balance", _balance, "allocate per-tensor precision under a payload budget")
    balance.add_argument("--capacity", type=int, required=True, action=_Once)
    balance.add_argument("--metric", choices=("mse", "mae", "max_abs"), default="mse")
    balance.add_argument("--radius", type=int, default=0)
    _capacity(balance, *FrontierLimits.__slots__)
    choice = balance.add_mutually_exclusive_group()
    choice.add_argument("--convert", type=Path, action=_Once, help="publish selected packed weights")
    _output(choice, required=False)

    def checkpoint(name, fn, help):
        sub = action(name, fn, help)
        sub.add_argument("directory", type=Path)
        sub.add_argument("--sha256", action=_Once, help="pin the catalog SHA-256")
        return sub

    checkpoint("inspect", _inspect, "read checked catalog and safetensors headers")
    verify = checkpoint("verify", _verify, "verify packed bytes and optionally regenerate from source")
    _capacity(verify, "chunk_bytes", "max_bytes", "max_work")
    verify.add_argument("--source", type=Path, action=_Once)
    unpack = checkpoint("unpack", _unpack, "export a decoded FP32 checkpoint")
    _capacity(unpack, "chunk_bytes", "max_bytes", "shard_bytes")
    _output(unpack)
    sample = checkpoint("sample", _sample, "inspect an encoded element, address and scale")
    quality = checkpoint("quality", _quality, "measure code frequencies or numerical loss")
    for sub in (sample, quality):
        sub.add_argument("name")
        sub.add_argument("--read-bytes", type=int, default=256 << 20)
        _capacity(sub, "chunk_bytes")
    sample.add_argument("index", type=int, nargs="+")
    quality.add_argument("--source", type=Path, action=_Once)

    def optional_packed(sub):
        sub.add_argument("--packed", type=Path, action=_Once)
        sub.add_argument("--catalog-sha256", action=_Once)
        _capacity(sub, "chunk_bytes")

    rewrite = action("rewrite", _rewrite, "build a replayable packed TensorIR graph")
    rewrite.add_argument("graph", type=Path)
    rewrite.add_argument("recipe", type=Path)
    optional_packed(rewrite)
    _output(rewrite)

    def transformed(name, fn, help):
        sub = action(name, fn, help)
        sub.add_argument("directory", type=Path)
        sub.add_argument("--sha256", action=_Once, help="pin the deployment SHA-256")
        sub.add_argument("--packed-bytes", type=int, default=256 << 20)
        sub.add_argument("--calibration-work", type=int, default=500_000_000)
        optional_packed(sub)
        return sub

    transformed("verify-rewrite", _check, "regenerate a transformed graph and verify its weights")
    assemble = transformed("inputs", _assemble, "assemble execution arguments from ordinary inputs and weights")
    assess_cmd = transformed("assess", _assess, "compare an original and transformed CPU invocation")
    for sub in (assemble, assess_cmd):
        sub.add_argument("--inputs", type=Path, action=_Once)
    assemble.add_argument("--read-bytes", type=int, default=256 << 20)
    _capacity(assess_cmd, "read_bytes")
    _output(assemble)
    assess_cmd.add_argument("--taps", action="store_true", help="also gate intermediate products")
    assess_cmd.add_argument("--elements", type=int, default=Limits().max_elements)
    assess_cmd.add_argument("--work", type=int, default=Limits().max_work)
    assess_cmd.add_argument("--results-bytes", type=int, default=256 << 20)
    assess_cmd.add_argument("--max-abs", type=float, action=_Once)
    assess_cmd.add_argument("--max-relative-l2", type=float, action=_Once)
    assess_cmd.add_argument("--min-cosine", type=float, action=_Once)

    def suite(sub):
        sub.add_argument("--batch", action="append", required=True, metavar="CASE[=CHECKPOINT]",
                         help="baseline invocation, omit checkpoint for a no-input graph")
        sub.add_argument("--labels", action="append", metavar="CASE=CHECKPOINT")
        sub.add_argument("--gates", type=Path, action=_Once, help="numeric and classification policy JSON")
        sub.add_argument("--elements", type=int, default=Limits().max_elements)
        sub.add_argument("--work", type=int, default=Limits().max_work)
        _capacity(sub, *Bounds.__slots__[1:])

    qualify_cmd = transformed("qualify", _qualify, "run or recheck a held-out accuracy suite")
    suite(qualify_cmd)
    evidence = qualify_cmd.add_mutually_exclusive_group()
    _output(evidence, required=False)
    evidence.add_argument("--check", type=Path, action=_Once, help="compare with recorded evidence")
    qualify_cmd.add_argument("--evidence-sha256", action=_Once)
    compare_cmd = action("compare", _compare, "choose among packed programs on identical cases")
    suite(compare_cmd)
    compare_cmd.add_argument("--variant", action="append", required=True, metavar="NAME=DEPLOYMENT")
    compare_cmd.add_argument("--weights", action="append", metavar="NAME=PACKED")
    compare_cmd.add_argument("--criterion", choices=("size", "error"), default="error")
    compare_cmd.add_argument("--packed-bytes", type=int, default=256 << 20)
    compare_cmd.add_argument("--calibration-work", type=int, default=500_000_000)
    _capacity(compare_cmd, "chunk_bytes", "capacity")
    _output(compare_cmd, required=False)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except (OSError, ArithmeticError, ValueError, ImportError) as exc:
        print(f"aigpu-lowp: {exc}", file=sys.stderr)
        return 1
