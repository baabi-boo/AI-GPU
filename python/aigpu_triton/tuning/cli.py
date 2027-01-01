# SPDX-License-Identifier: Apache-2.0
"""Plan, measure and independently verify JIT tuning studies and dispatch tables."""

from __future__ import annotations

import argparse
from dataclasses import asdict, fields
from pathlib import Path
import sys

from aigpu_cc import rv64
from aigpu_cc.bundle import read_file
from aigpu_cc.cli import _Once, _print
from aigpu_cc.ir.codec import decode_json
from aigpu_cc.ir.types import integer

from ..contracts import require
from ..runtime import SimX
from . import calibration
from .analysis import Analysis, Contrast, Envelope
from .application import run_application, verify_application
from .campaign import Campaign
from .cost import Breakdown
from .design import read_design
from .measure import measure, reopen, verify
from .oracle import Disagreement, prepare
from .policy import MAX_SPEC_BYTES, OBJECTIVES
from .rows import Rows
from .samples import Case, Corpus
from .select import select
from .store import MissingDecision, Store
from .table import DispatchTable


def _design(args):
    aliases = tuple(args.language_alias) if args.language_alias else ("tl",)
    return read_design(args.source, args.request, aliases=aliases)


def _corpus(args, design):
    if args.calibration is not None:
        require(args.expected is None, "--calibration already contains any expected outputs")
        return calibration.load(design, args.calibration, expected_sha256=args.calibration_sha256)
    require(args.calibration_sha256 is None, "--calibration-sha256 requires --calibration")
    if args.cases is not None:
        require(args.expected is None, "provide expected paths inside --cases")
        data = read_file(args.cases, limit=MAX_SPEC_BYTES)
        files = decode_json(data, limit=MAX_SPEC_BYTES)
        require(type(files) is list and all(type(item) is dict for item in files),
                "expected a JSON list of calibration files")
        for item in files:
            for name in ("inputs", "expected"):
                if item.get(name) is not None:
                    require(type(item[name]) is str and item[name], "invalid case file path")
                    item[name] = str(args.cases.parent / item[name])
        return Corpus.read(design, files)
    return Corpus(design, (Case.read(design, args.inputs, expected=args.expected),))


def _backend(args):
    env = rv64.Environment.open(args.build, args.runtime)
    return SimX(env, cache=args.cache, build_timeout_s=args.build_timeout)


def _plan(args):
    selection = select(_design(args), cases=1 if args.case_count is None else args.case_count)
    _print(selection.describe())


def _explain(args):
    design = _design(args)
    breakdown = Breakdown.compute(design, args.index)
    if args.format == "stages":
        _print(breakdown.describe())
    elif args.format == "kernel":
        _print(breakdown.variant.describe())
    elif args.format == "rows":
        _print(Rows.inspect(breakdown.plan).describe())
    else:
        _print(breakdown.plan.describe())


def _preflight(args):
    prepared = prepare(_corpus(args, _design(args)))
    _print({"preflight_sha256": prepared.digest(), **prepared.describe()})


def _pack(args):
    corpus = _corpus(args, _design(args))
    digest = calibration.save(corpus, args.output)
    _print({"calibration_sha256": digest, "corpus_sha256": corpus.digest(),
            "cases": len(corpus.cases), "key": corpus.key, "bytes": corpus.nbytes})


def _measure(args):
    corpus = _corpus(args, _design(args))
    require(not args.require_cached or args.cache is not None, "--require-cached needs --cache")
    with _backend(args) as device:
        result = measure(device, corpus, args.output, require_cached=args.require_cached,
                         timeout_s=args.timeout)
    _print(result.summary())


def _study(args):
    design = reopen(args.study)
    corpus = _corpus(args, design)
    return verify(corpus, args.study, expected_sha256=args.sha256, timeout_s=args.timeout), corpus


def _verify(args):
    study, _ = _study(args)
    _print(study.summary() if args.format == "summary" else study.describe())


def _profile(args):
    study, corpus = _study(args)
    samples = study.board.observations
    ordinal = integer(args.ordinal, "trial ordinal", 0, len(samples)-1)
    case = corpus.cases[samples[ordinal].trial.case]
    profile = study.profile(ordinal, case, timeout_s=args.timeout)
    _print(profile.trace() if args.format == "trace" else profile.describe())


def _analyze(args):
    study, _ = _study(args)
    values = {f.name: getattr(args, f.name) for f in fields(Envelope) if getattr(args, f.name) is not None}
    analysis = Analysis.compute(study, objective=args.objective, envelope=Envelope(**values))
    _print(analysis.describe())


def _compare(args):
    study, _ = _study(args)
    for index in (args.reference, args.candidate):
        require(index in study.selection.selected, f"configuration {index} was not measured")
    _print(Contrast.compare(study, args.reference, args.candidate, args.objective).describe())


def _inventory(args):
    require(args.store.is_dir(), "study store does not exist")
    inventory = Store(args.store).inventory()
    _print({"entries": [asdict(entry) for entry in inventory.entries], "nbytes": inventory.nbytes})


def _audit(args):
    require(args.store.is_dir(), "study store does not exist")
    require(args.runtime is None or args.build is not None, "--runtime requires --build")
    environment = None
    if args.build is not None:
        environment = rv64.Environment.open(args.build, args.runtime)
    store = Store(args.store)
    corpus = None
    if args.calibration is not None:
        entries = store.inventory().entries
        require(any(item.key == args.key for item in entries), "unknown tuning store entry")
        design = reopen(store.directory / args.key / "study")
        corpus = calibration.load(design, args.calibration)
    study = store.audit(args.key, expected_sha256=args.sha256, target=environment, corpus=corpus,
                        timeout_s=args.timeout)
    _print(study.summary())


def _campaign_plan(args):
    campaign = Campaign.read(args.declaration)
    plan = campaign.plan()
    result = plan.describe()
    if args.preflight:
        result["preflight_sha256"] = [p.digest() for p in plan.prepare()]
    _print(result)


def _campaign(args):
    campaign = Campaign.read(args.declaration)
    require(not args.require_cached or args.cache is not None, "--require-cached needs --cache")
    with _backend(args) as device:
        result = campaign.measure(device, args.output, require_cached=args.require_cached,
                                  timeout_s=args.timeout)
    _print({"campaign_result_sha256": result.digest(), **result.describe()})


def _campaign_verify(args):
    campaign = Campaign.read(args.declaration)
    result = campaign.verify(args.directory, expected_sha256=args.sha256, timeout_s=args.timeout)
    _print({"campaign_result_sha256": result.digest(), **result.describe()})


def _table(args):
    return DispatchTable.read(args.table, expected_sha256=args.table_sha256)


def _inspect(args):
    table = _table(args)
    result = table.describe()
    if args.audit is not None:
        result["audit"] = table.audit(args.audit)
    _print(result)


def _run(args):
    design = _design(args)
    table = _table(args)
    sample = Case.read(design, args.inputs, expected=args.expected)
    with _backend(args) as device:
        result = run_application(device, table, design, sample, args.output, timeout_s=args.timeout)
    _print({"application_sha256": result.digest(), **result.describe()})


def _application(args):
    design = _design(args)
    table = _table(args)
    sample = Case.read(design, args.inputs, expected=args.expected)
    result = verify_application(table, design, sample, args.directory, expected_sha256=args.sha256,
                                timeout_s=args.timeout)
    if args.format == "summary":
        _print({"application_sha256": result.digest(), **result.describe()})
    elif args.format == "profile":
        _print(result.profile.describe())
    else:
        _print(result.profile.trace())


def _cases(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--inputs", type=Path, action=_Once, help="safetensors checkpoint of live inputs")
    group.add_argument("--cases", type=Path, action=_Once, help="JSON list of named safetensors paths")
    group.add_argument("--calibration", type=Path, action=_Once, help="saved case archive")
    parser.add_argument("--expected", type=Path, action=_Once, help="independent single-case outputs")
    parser.add_argument("--calibration-sha256", action=_Once)


def _device(parser, *, cached=False):
    parser.add_argument("--build", type=Path, required=True, action=_Once)
    parser.add_argument("--runtime", type=Path, action=_Once)
    parser.add_argument("--cache", type=Path, action=_Once, required=cached,
                        help="owner-controlled native executable cache")
    parser.add_argument("--build-timeout", type=int, default=120)
    parser.add_argument("--timeout", type=int, default=120)
    if not cached:
        parser.add_argument("--require-cached", action="store_true")


def parser():
    root = argparse.ArgumentParser(prog="aigpu-tune", description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)

    def action(name, function, description, *, source=False, output=False, cases=False,
               study=False, table=False):
        p = commands.add_parser(name, help=description, allow_abbrev=False)
        p.set_defaults(function=function)
        if source:
            p.add_argument("source", type=Path)
            p.add_argument("request", type=Path, help="JSON search request")
            p.add_argument("--language-alias", action="append")
        if output:
            p.add_argument("-o", "--output", type=Path, action=_Once, required=True,
                           help="new output directory")
        if study:
            p.add_argument("study", type=Path)
            p.add_argument("--sha256", action=_Once, help="expected study digest")
            p.add_argument("--timeout", type=int, default=120)
        if cases or study:
            _cases(p)
        if table:
            p.add_argument("table", type=Path, help="dispatch.json")
            p.add_argument("--table-sha256", action=_Once, required=True)
        return p

    plan = action("plan", _plan, "predict admission and resources without reading data", source=True)
    plan.add_argument("--case-count", type=int, action=_Once)
    explain = action("explain", _explain, "inspect one static specialization in detail", source=True)
    explain.add_argument("index", type=int)
    explain.add_argument("--format", choices=("stages", "kernel", "plan", "rows"), default="stages")
    action("preflight", _preflight, "check selected variants against baseline and expected values",
           source=True, cases=True)
    action("pack", _pack, "save a bounded calibration corpus", source=True, cases=True, output=True)
    _device(action("measure", _measure, "measure a complete SimX race",
                   source=True, cases=True, output=True))
    check = action("verify", _verify, "verify a study using the exact measured inputs", study=True)
    check.add_argument("--format", choices=("summary", "evidence"), default="summary")
    profile = action("profile", _profile, "recheck the study and inspect a trial", study=True)
    profile.add_argument("ordinal", type=int)
    profile.add_argument("--format", choices=("profile", "trace"), default="profile")
    analysis = action("analyze", _analyze, "inspect common rounds and constrained finalists", study=True)
    analysis.add_argument("--objective", choices=OBJECTIVES, action=_Once)
    for f in fields(Envelope):
        analysis.add_argument("--" + f.name.replace("_", "-"), type=int, action=_Once)
    compare = action("compare", _compare, "pair two measured configurations by case and round", study=True)
    compare.add_argument("reference", type=int)
    compare.add_argument("candidate", type=int)
    compare.add_argument("--objective", choices=OBJECTIVES, default="cycles")
    inventory = action("inventory", _inventory, "list tuning store metadata without replay")
    inventory.add_argument("store", type=Path)
    audit = action("audit", _audit, "replay one persistent tuning decision without executing device code")
    audit.add_argument("store", type=Path)
    audit.add_argument("key")
    audit.add_argument("--calibration", action=_Once, type=Path, help="original inputs for exact entries")
    audit.add_argument("--build", type=Path, action=_Once, help="also check local environment identity")
    audit.add_argument("--runtime", type=Path, action=_Once)
    audit.add_argument("--sha256", action=_Once)
    audit.add_argument("--timeout", type=int, default=120)
    static = action("campaign-plan", _campaign_plan, "check admission across multiple workloads")
    static.add_argument("declaration", type=Path)
    static.add_argument("--preflight", action="store_true")
    multi = action("campaign", _campaign, "measure workloads and export a storage-bounded portfolio",
                   output=True)
    multi.add_argument("declaration", type=Path)
    _device(multi)
    replay = action("verify-campaign", _campaign_verify, "verify all studies, choices and exported images")
    replay.add_argument("declaration", type=Path)
    replay.add_argument("directory", type=Path)
    replay.add_argument("--sha256", action=_Once)
    replay.add_argument("--timeout", type=int, default=120)
    inspect = action("table", _inspect, "inspect a pinned deployment table", table=True)
    inspect.add_argument("--audit", type=Path, action=_Once, help="directory of exported images")
    dispatch = action("run", _run, "execute a measured selection from a trusted local cache",
                      source=True, table=True, output=True)
    dispatch.add_argument("--inputs", type=Path, action=_Once)
    dispatch.add_argument("--expected", type=Path, action=_Once)
    _device(dispatch, cached=True)
    application = action("verify-run", _application, "verify a deployment run and output checkpoint",
                         source=True, table=True)
    application.add_argument("directory", type=Path)
    application.add_argument("--inputs", type=Path, action=_Once)
    application.add_argument("--expected", type=Path, action=_Once)
    application.add_argument("--sha256", action=_Once, help="expected application digest")
    application.add_argument("--timeout", type=int, default=120)
    application.add_argument("--format", choices=("summary", "profile", "trace"), default="summary")
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        args.function(args)
    except (rv64.DeviceError, rv64.InvocationError) as exc:
        print(f"aigpu-tune: {exc}", file=sys.stderr)
        return 2
    except Disagreement as exc:
        _print({
            "outcome": "mismatch", "case": exc.case, "variant": exc.variant, "phase": exc.phase,
            "comparisons": [comparison.describe() for comparison in exc.comparisons],
        })
        return 3
    except (ArithmeticError, MissingDecision, rv64.CacheMiss, ImportError, OSError, ValueError) as exc:
        print(f"aigpu-tune: {exc}", file=sys.stderr)
        return 1
    return 0
