# SPDX-License-Identifier: Apache-2.0
"""Fit, train, verify and deploy low-rank TensorIR adapters."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .. import autodiff as ad, rv64, training as tr
from ..bundle import publish_new, read_file
from ..cli import _Once, _load_graph, _print, _source_options
from ..ir import InvalidIR, dumps, fingerprint
from ..ir.types import integer
from ..training.config import MAX_RECIPE
from ..training.data import signature
from .calibration import calibrate
from .composition import CompositionBudget, Term, blend, concatenate
from .config import MAX_POLICY, MODES, Recipe, Target
from .fit import FitBudget, fit
from .geometry import discover
from .interchange import MAX_MAP, NameMap
from .native import replay_native, run_native
from .package import Package
from .plan import Plan
from .training import FineTune, optimizer
from .verify import AuditBudget, audit


def _plan(args):
    source = _load_graph(args)
    spec = Recipe.loads(read_file(args.recipe, limit=MAX_POLICY))
    if args.base is None:
        return Plan(source, spec)
    return Plan.from_checkpoint(source, spec, args.base)


def _package(args):
    return Package.read(args.package, expected_sha256=args.sha256)


def _save(bank, args, *, report=None):
    package = Package(bank)
    package.write(args.output)
    _print({"package_sha256": package.digest, **bank.describe(), **(report or {})})


def _choose(args):
    source = _load_graph(args)
    sites = {g.weight: g for g in discover(source)}
    if args.command == "discover":
        _print({"source_sha256": fingerprint(source), "projections": [g.describe() for g in sites.values()]})
        return
    keys = args.target if args.target is not None else tuple(sites)
    targets = []
    for key in keys:
        if key not in sites:
            raise InvalidIR(f"{key}: no eligible projection")
        if args.rank > sites[key].rank_limit:
            raise InvalidIR(f"{key}: rank exceeds {sites[key].rank_limit}")
        targets.append(Target(key, args.rank, args.alpha, args.mode, args.precision,
                              args.rank_stabilized, args.dropout, args.floor))
    recipe = Recipe(targets)
    publish_new(args.output, recipe.dumps(pretty=True))
    _print(recipe.describe())


def _inspect(args):
    plan = _plan(args)
    _print({"plan_sha256": plan.digest, **plan.describe()})


def _new(args):
    plan = _plan(args)
    if args.command == "init":
        bank = plan.initialize(seed=args.seed)
    elif args.command == "pack":
        bank = plan.read(args.factors, expected_sha256=args.bank_sha256)
    else:
        mapping = NameMap.loads(read_file(args.mapping, limit=MAX_MAP))
        bank = mapping.read(plan, args.named, foreign=args.foreign, allow_extra=args.allow_extra,
                            expected_sha256=args.bank_sha256)
    _save(bank, args)


def _batches(plan, paths, *, multiple):
    from ..frontend import read_checkpoint
    if not plan.arguments:
        if paths:
            raise InvalidIR("this graph has no source arguments")
        return [{}]
    if not paths:
        raise InvalidIR("supply a --batch checkpoint for the source arguments")
    integer(len(paths), "number of input batches", 1, 256 if multiple else 1)
    amount = sum(t.nbytes for t in plan.arguments.values())
    if amount*len(paths) > 512 << 20:
        raise InvalidIR("aggregate source batches exceed 512 MiB")
    return [read_checkpoint(plan.original, path, max_bytes=amount) for path in paths]


def _trained(plan, path):
    from aigpu_sdk.weights import open_weights
    from ..frontend import load_bindings

    dtypes = {"F32": "fp32", "F16": "fp16", "BF16": "bf16"}
    with open_weights(path) as source:
        specs = {}
        for key, base in plan.base.items():
            if key not in source or source.info(key).dtype not in dtypes:
                raise InvalidIR(f"missing floating-point tuned projection {key!r}")
            specs[key] = base.type.cast(dtypes[source.info(key).dtype])
        return load_bindings(signature(specs), source, exact=True,
                             max_bytes=sum(spec.nbytes for spec in specs.values()))


def _fit(args):
    plan = _plan(args)
    budget = FitBudget(max_work=args.svd_work)
    budget.admit(plan)
    calibration = None
    if args.batch:
        calibration = calibrate(plan, _batches(plan, args.batch, multiple=True))
    tuned = _trained(plan, args.tuned)
    result = fit(plan, tuned, byte_limit=args.byte_limit, budget=budget, calibration=calibration)
    report = {"fit": result.describe()}
    if calibration is not None:
        report["calibration"] = calibration.describe()
    _save(result.bank, args, report=report)


def _emit(args):
    package = _package(args)
    bank = package.bank
    plan = bank.plan
    outputs = {"source": plan.source, "frozen": plan.original, "training": plan.training,
               "inference": plan.inference, "materialize": plan.merge}
    report = {"package_sha256": package.digest, "member": args.member}
    if args.member in ("factors", "base"):
        if args.member == "factors":
            receipt = bank.write(args.output)
        else:
            from ..frontend import write_checkpoint
            if not package.dynamic:
                raise InvalidIR("this source has no dynamic projection weights")
            receipt = write_checkpoint(args.output, package.dynamic)
        report["tensors"] = dict(receipt.digests)
    elif args.member == "recipe":
        publish_new(args.output, plan.recipe.dumps(pretty=True))
    elif args.member == "keys":
        publish_new(args.output, NameMap.modules(plan).dumps(pretty=True))
    else:
        if args.member == "specialized":
            graph = bank.inference_graph()
        elif args.member == "merged":
            graph = bank.merge_reference()
            report.update(target="reference", equivalence="unchecked")
        else:
            graph = outputs[args.member]
        publish_new(args.output, dumps(graph))
        report["graph_sha256"] = fingerprint(graph)
    _print(report)


def _data(args):
    package = _package(args)
    plan = package.plan
    if args.command == "status":
        _print({"package_sha256": package.digest, **package.describe(), "plan": plan.describe()})
    elif args.command == "batch":
        from ..frontend import write_checkpoint
        batch = _batches(plan, args.batch, multiple=False)[0]
        values = plan.batch(batch, seed=args.seed, attempt=args.attempt)
        if not values:
            raise InvalidIR("there are no training batch arguments")
        receipt = write_checkpoint(args.output, values)
        _print({"package_sha256": package.digest, "tensors": dict(receipt.digests)})
    elif args.command == "calibrate":
        batches = _batches(plan, args.batch, multiple=True)
        _print(calibrate(plan, batches, floor=args.floor).describe())
    else:
        mapping = NameMap.loads(read_file(args.mapping, limit=MAX_MAP))
        receipt = mapping.export(package.bank, args.output, max_shard_bytes=args.shard_bytes)
        _print({"package_sha256": package.digest, "tensors": dict(receipt.digests)})


def _optimizer(args):
    bank = _package(args).bank
    if args.optimizer is not None:
        if args.command == "prepare" and any(getattr(args, key) is not None for key in _NEW_OPTIONS):
            raise InvalidIR("choose --optimizer or the individual training options")
        recipe = tr.Recipe.loads(read_file(args.optimizer, limit=MAX_RECIPE))
    else:
        if args.loss is None or args.rate is None:
            raise InvalidIR("provide --optimizer or at least --loss and --rate")
        method = {"adamw": tr.AdamW, "sgd": tr.SGD, "lion": tr.Lion, "adafactor": tr.Adafactor}
        recipe = optimizer(
            bank.plan, args.loss, tr.Schedule(args.rate), method=method[args.method or "adamw"](),
            freeze_a=bool(args.freeze_a), weight_decay=0. if args.weight_decay is None else args.weight_decay,
            output_schedule=tr.Schedule(args.b_rate) if args.b_rate is not None else None,
            magnitude_schedule=tr.Schedule(args.magnitude_rate) if args.magnitude_rate is not None else None,
            clip_norm=args.clip_norm, accumulation=1 if args.accumulation is None else args.accumulation,
            policy=ad.Policy(low_precision_products=bool(args.low_precision_products)),
        )
    tune = FineTune(bank, recipe, max_state_bytes=args.state_limit)
    if args.command == "prepare":
        _print(tune.write(args.output))
        return
    state = tune.program.read(args.state, max_bytes=args.state_limit, expected_sha256=args.state_sha256)
    _save(tune.extract(state), args, report={"state_sha256": state.digest, "clock": state.clock.describe()})


def _audit(args):
    package = _package(args)
    bank = package.bank
    budget = AuditBudget(max_work=args.audit_work)
    count = len(args.batch) if args.batch else 1
    budget.admit(bank.plan, count)
    tolerance = rv64.Tolerance(rtol=args.rtol, atol=args.atol)
    batches = _batches(bank.plan, args.batch, multiple=args.command == "audit")
    if args.command == "audit":
        result = audit(bank, batches, tolerance=tolerance, budget=budget)
        report = result.describe()
    else:
        settings = dict(timeout_s=args.timeout, tolerance=tolerance, budget=budget,
                        oracle=rv64.Tolerance(rtol=args.oracle_rtol, atol=args.oracle_atol))
        if args.command == "run":
            from ..rv64.tile_cli import policy_options
            options = rv64.Options(block=args.block, max_blocks=args.max_blocks,
                                   mode=args.mode, **policy_options(args))
            env = rv64.Environment.open(args.build, args.runtime)
            result = run_native(bank, batches[0], env, args.output, options=options, **settings)
        else:
            result = replay_native(bank, batches[0], args.run, expected_sha256=args.run_sha256, **settings)
        report = {"evidence_sha256": result.digest, **result.describe()}
    if result.passed and args.deploy is not None:
        publish_new(args.deploy, dumps(result.merged))
        report["deployment"] = str(args.deploy)
    _print({"package_sha256": package.digest, **report})
    return 0 if result.passed else 3


def _mix(args):
    budget = CompositionBudget()
    integer(len(args.packages), "adapter term count", 1, budget.max_terms)
    if len(args.packages) != len(args.coefficient):
        raise InvalidIR("provide one --coefficient per --package")
    if args.byte_limit is not None and args.form != "compress":
        raise InvalidIR("a byte limit requires --form compress")
    terms = []
    total = 0
    for path, coefficient in zip(args.packages, args.coefficient, strict=True):
        bank = Package.read(path).bank
        plan = bank.plan
        total += plan.parameter_bytes+sum(t.type.nbytes for t in plan.base.values())
        total += sum(c.type.nbytes for c in plan.source.constants)
        if total > budget.max_input_bytes:
            raise InvalidIR("source packages exceed aggregate model tensor byte limit")
        terms.append(Term(bank, coefficient))
    if args.form in ("parallel", "materialized"):
        result = concatenate(terms, mode=args.form, budget=budget)
        _save(result, args, report={"terms": [t.describe() for t in terms]})
        return
    source = blend(terms, budget=budget)
    if args.form == "compress":
        result = fit(source.plan, source.weights, byte_limit=args.byte_limit)
        _save(result.bank, args, report={"blend": source.describe(), "fit": result.describe()})
        return
    graph = source.deploy()
    publish_new(args.output, dumps(graph))
    _print({"target": "reference", "graph_sha256": fingerprint(graph), "blend": source.describe()})


def _output(cmd):
    cmd.add_argument("-o", "--output", type=Path, action=_Once, required=True, help="new output path")


def _batch(cmd):
    cmd.add_argument("--batch", type=Path, action="append", help="source safetensors inputs without factors")


_NEW_OPTIONS = (
    "loss", "rate", "b_rate", "magnitude_rate", "weight_decay", "clip_norm", "accumulation",
    "method", "freeze_a", "low_precision_products",
)


def _training_options(cmd, *, prepare):
    cmd.add_argument("--optimizer", type=Path, action=_Once, required=not prepare,
                     help="complete TensorIR training recipe")
    cmd.add_argument("--state-limit", type=int, default=256 << 20)
    if not prepare:
        cmd.add_argument("--state", type=Path, action=_Once, required=True)
        cmd.add_argument("--state-sha256", action=_Once)
        return
    cmd.add_argument("--loss", action=_Once)
    cmd.add_argument("--method", choices=("sgd", "adamw", "lion", "adafactor"), action=_Once)
    cmd.add_argument("--rate", type=float, action=_Once)
    cmd.add_argument("--b-rate", type=float, action=_Once)
    cmd.add_argument("--magnitude-rate", type=float, action=_Once)
    cmd.add_argument("--weight-decay", type=float, action=_Once)
    cmd.add_argument("--clip-norm", type=float, action=_Once)
    cmd.add_argument("--accumulation", type=int, action=_Once)
    cmd.add_argument("--freeze-a", action="store_true", default=None)
    cmd.add_argument("--low-precision-products", action="store_true", default=None)


def _audit_options(cmd, name):
    _batch(cmd)
    cmd.add_argument("--deploy", type=Path, action=_Once, help="publish merged graph only on success")
    cmd.add_argument("--rtol", type=float, default=0., help="relative model equivalence tolerance")
    cmd.add_argument("--atol", type=float, default=0., help="absolute model equivalence tolerance")
    cmd.add_argument("--audit-work", type=int, default=AuditBudget().max_work)
    if name == "audit":
        return
    cmd.add_argument("--oracle-rtol", type=float, default=0., help="RV64 vs interpreter relative tolerance")
    cmd.add_argument("--oracle-atol", type=float, default=0., help="RV64 vs interpreter absolute tolerance")
    cmd.add_argument("--timeout", type=int, default=300)
    if name == "verify":
        cmd.add_argument("--run", type=Path, required=True, action=_Once)
        cmd.add_argument("--run-sha256", required=True, action=_Once)
        return
    from ..rv64.tile_cli import add_policy
    _output(cmd)
    cmd.add_argument("--build", type=Path, action=_Once, required=True)
    cmd.add_argument("--runtime", type=Path, action=_Once)
    cmd.add_argument("--block", type=int, default=16)
    cmd.add_argument("--max-blocks", type=int, default=32)
    cmd.add_argument("--mode", choices=tuple(m.value for m in rv64.Mode), default="grouped")
    add_policy(cmd)


def parser():
    root = argparse.ArgumentParser(prog="aigpu-adapt", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, func, text):
        cmd = commands.add_parser(name, help=text, allow_abbrev=False)
        cmd.set_defaults(func=func)
        return cmd

    def source(name, func, text):
        cmd = command(name, func, text)
        _source_options(cmd)
        if name not in ("discover", "select"):
            cmd.add_argument("--recipe", type=Path, required=True, action=_Once)
            cmd.add_argument("--base", type=Path, action=_Once, help="checkpoint of dynamic projection weights")
        if name not in ("discover", "plan"):
            _output(cmd)
        return cmd

    def package(name, func, text):
        cmd = command(name, func, text)
        cmd.add_argument("package", type=Path, help="adapter package directory")
        cmd.add_argument("--sha256", action=_Once, help="pin package digest")
        if name not in ("status", "audit", "calibrate", "run", "verify"):
            _output(cmd)
        return cmd

    source("discover", _choose, "list adaptable tied and untied projection weights")
    select = source("select", _choose, "write a common-rank recipe for chosen weights or all eligible weights")
    select.add_argument("--target", action="append", help="projection weight name, repeat for multiple")
    select.add_argument("--rank", type=int, required=True, action=_Once)
    select.add_argument("--alpha", type=float, action=_Once)
    select.add_argument("--rank-stabilized", action="store_true")
    select.add_argument("--mode", choices=MODES, default="parallel")
    select.add_argument("--precision", choices=("base", "fp32"), default="fp32")
    select.add_argument("--dropout", type=float, default=0.)
    select.add_argument("--floor", type=float, action=_Once, help="direction norm floor for dora")
    source("plan", _inspect, "check the complete source transformation and derived signatures")
    init = source("init", _new, "initialize a new adapter package")
    init.add_argument("--seed", type=int, default=0)
    pack = source("pack", _new, "embed a verified factor checkpoint in a portable package")
    pack.add_argument("--factors", type=Path, action=_Once, required=True)
    pack.add_argument("--bank-sha256", action=_Once)
    tensors = source("import", _new, "import conventional linear or convolution factors")
    tensors.add_argument("--named", type=Path, action=_Once, required=True)
    tensors.add_argument("--mapping", type=Path, action=_Once, required=True)
    tensors.add_argument("--bank-sha256", action=_Once)
    tensors.add_argument("--foreign", action="store_true", help="accept unverified external provenance")
    tensors.add_argument("--allow-extra", action="store_true")
    fit = source("fit", _fit, "extract low-rank factors from a tuned projection checkpoint")
    fit.add_argument("--tuned", type=Path, action=_Once, required=True)
    fit.add_argument("--byte-limit", type=int, action=_Once, help="enable global rank allocation")
    fit.add_argument("--svd-work", type=int, default=FitBudget().max_work)
    _batch(fit)
    package("status", _data, "recompile a package and report its identities and types")
    export = package("export", _data, "export selected factor keys to safetensors")
    export.add_argument("--mapping", type=Path, action=_Once, required=True)
    export.add_argument("--shard-bytes", type=int, default=2 << 30)
    emit = package("emit", _emit, "export graph entry points, recipe or factor weights")
    emit.add_argument("--member", action=_Once, required=True,
                      choices=("source", "base", "recipe", "keys", "training", "inference", "materialize",
                               "frozen", "specialized", "merged", "factors"))
    calibrate = package("calibrate", _data, "measure diagonal activation moments for the source model")
    _batch(calibrate)
    calibrate.add_argument("--floor", type=float, default=1.e-6)
    batch = package("batch", _data, "write a training microbatch including replayable dropout masks")
    _batch(batch)
    batch.add_argument("--seed", type=int, action=_Once)
    batch.add_argument("--attempt", type=int, default=0)
    _training_options(package("prepare", _optimizer, "emit training inputs, state and step graph"), prepare=True)
    _training_options(package("recover", _optimizer, "extract a package from accepted state"), prepare=False)
    for name, text in (("audit", "evaluate merge equivalence on host reference examples"),
                       ("run", "compile, run and compare three RV64 models on SimX"),
                       ("verify", "replay a pinned three-phase RV64 audit")):
        _audit_options(package(name, _audit, text), name)
    mix = command("mix", _mix, "combine additive factors or affine-combine materialized weights")
    mix.add_argument("--package", dest="packages", type=Path, action="append", required=True)
    mix.add_argument("--coefficient", type=float, action="append", required=True)
    mix.add_argument("--form", choices=("parallel", "materialized", "blend", "compress"), required=True)
    mix.add_argument("--byte-limit", type=int, action=_Once)
    _output(mix)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except (ArithmeticError, OSError, ValueError, ImportError, RuntimeError) as exc:
        print(f"aigpu-adapt: {exc}", file=sys.stderr)
        return 1
