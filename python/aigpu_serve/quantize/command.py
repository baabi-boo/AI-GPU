# SPDX-License-Identifier: Apache-2.0
"""Local command-line calibration, archive inspection and checkpoint conversion."""

from __future__ import annotations

import argparse
from pathlib import Path

from aigpu_sdk.safetensors_io import SafetensorsError

from .. import cli_options
from ..deployment import LocalCheckpoint
from ..errors import InvalidModel, InvalidRequest, ResourceLimit, check
from ..evaluation import emit, input_rows
from ..model import ModelOptions
from ..parameters import Storage
from .allocation import survey
from .archive import ArchiveLimits, load, save
from .calibration import SamplingLimits, calibrate
from .conversion import convert, preview
from .frontier import SearchLimits
from .plan import Conversion
from .policy import Recipe


def _register(commands, name, description, callback):
    parser = commands.add_parser(name, help=description, description=description, allow_abbrev=False,
                                  formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.set_defaults(run=callback, needs_model=False)
    return parser


def _archive_options(parser):
    defaults = ArchiveLimits()
    group = parser.add_argument_group("profile limits")
    group.add_argument("--moment-bytes", type=cli_options.size, default=defaults.moment_bytes,
                       help="maximum per-profile moment bytes")
    group.add_argument("--header-bytes", type=cli_options.size, default=defaults.header_bytes,
                       help="maximum per-profile metadata bytes")


def _source_options(parser):
    defaults = Storage()
    parser.add_argument("checkpoint", type=Path, help="dense checkpoint directory with config.json")
    parser.add_argument("--read-size", type=cli_options.size, default=defaults.chunk_bytes,
                        help="maximum decoded tile and individual checkpoint read")
    parser.add_argument("--payload-limit", type=cli_options.size, default=defaults.payload_limit,
                        help="tensor payload limit for each checkpoint")
    parser.add_argument("--only", action="append", default=[], metavar="NAME",
                        help="select an exact logical projection name, repeatable")


def _fitting_options(parser):
    defaults = Recipe()
    fit = parser.add_argument_group("weight fitting")
    fit.add_argument("--format", choices=("gptq_v2", "gptq", "awq_gemm"), default=defaults.format)
    fit.add_argument("--bits", type=int, choices=(2, 3, 4, 8), default=defaults.bits)
    fit.add_argument("--group-size", type=int, default=defaults.group_size, help="input channels per group or -1")
    fit.add_argument("--scale-type", choices=("F16", "F32"), default=defaults.scale_type)
    fit.add_argument("--reorder", action="store_true", help="fit GPTQ groups by descending activation energy")
    fit.add_argument("--symmetric", action="store_true", help="fix zero point at midpoint")
    fit.add_argument("--clip-steps", type=int, default=defaults.clip_steps)
    fit.add_argument("--min-range", type=float, default=defaults.min_range)
    fit.add_argument("--zero-radius", type=int, default=defaults.zero_radius)
    fit.add_argument("--refinements", type=int, default=defaults.refinements)
    fit.add_argument("--profile", type=Path, help="input activation archive")
    fit.add_argument("--profile-sha256", help="expected SHA-256 of the entire profile")
    fit.add_argument("--missing", choices=("error", "uniform"), default="error",
                     help="policy for unobserved projections in the archive")
    selection = parser.add_argument_group("selection and publication")
    selection.add_argument("--exclude", action="append", metavar="NAME", default=[],
                           help="retain one exact logical projection, repeatable")
    selection.add_argument("--include-head", action="store_true", help="consider untied vocabulary head")
    selection.add_argument("--allow-growth", action="store_true", help="also pack layers that save no bytes")
    selection.add_argument("--shard-bytes", type=cli_options.size, default=Conversion().max_shard_bytes)
    selection.add_argument("--max-error", type=float, help="reject any larger absolute weight error")
    selection.add_argument("--max-rms", type=float, help="reject any larger per-projection weight RMS error")
    budget = parser.add_argument_group("mixed dense and packed allocation")
    budget.add_argument("--target-bytes", type=cli_options.size, help="fit projections to a tensor payload cap")
    budget.add_argument("--max-packed", type=int, help="upper bound on allocated projections")
    budget.add_argument("--search-states", type=int, help="maximum states in a search table")
    budget.add_argument("--search-transitions", type=int, help="maximum search transitions")
    budget.add_argument("--search-masks", type=cli_options.size, help="logical selection bitset budget")


def add_commands(commands):
    collect = _register(commands, "calibrate", "Measure input channels on local JSONL documents", _calibrate)
    _source_options(collect)
    _archive_options(collect)
    cli_options.add_text(collect)
    collect.add_argument("input", type=Path, help="JSONL file or '-' for stdin")
    collect.add_argument("--output", type=Path, required=True, help="new calibration archive")
    collect.add_argument("--line-bytes", type=cli_options.size, default=1 << 20)
    collect.add_argument("--details", action="store_true", help="include per-layer coverage")
    limits = SamplingLimits()
    collect.add_argument("--documents", type=int, default=limits.documents, help="maximum documents")
    collect.add_argument("--tokens", type=int, default=limits.tokens, help="maximum total tokens")
    collect.add_argument("--chunk", type=int, default=limits.chunk, help="score this many tokens at a time")
    collect.add_argument("--kv-budget", type=cli_options.size, default=limits.cache_bytes)
    collect.add_argument("--weight-cache", type=cli_options.size, default=Storage().cache_bytes)
    collect.add_argument("--context", type=int, help="restrict checkpoint context")
    collect.add_argument("--page-size", type=int, default=ModelOptions().page_size)

    inspect = _register(commands, "calibration-info", "Validate and summarize a calibration archive", _info)
    _archive_options(inspect)
    inspect.add_argument("profile", type=Path)
    inspect.add_argument("--profile-sha256", help="expected archive digest")
    inspect.add_argument("--details", action="store_true", help="include per-layer coverage")

    join = _register(commands, "calibration-merge", "Combine compatible calibration batches", _merge)
    _archive_options(join)
    join.add_argument("profiles", type=Path, nargs="+", help="input archives in reduction order")
    join.add_argument("--output", type=Path, required=True)
    join.add_argument("--details", action="store_true", help="include per-layer coverage")

    pack = _register(commands, "pack-weights", "Plan or export a verified packed checkpoint", _pack)
    _source_options(pack)
    _archive_options(pack)
    _fitting_options(pack)
    mode = pack.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="preview layout, fitting only with --target-bytes")
    mode.add_argument("--output", type=Path, help="new directory for converted model")
    pack.add_argument("--details", action="store_true", help="include projection and fit records")


def _bounds(args):
    return ArchiveLimits(moment_bytes=args.moment_bytes, header_bytes=args.header_bytes)


def _storage(args):
    return Storage(chunk_bytes=args.read_size, cache_bytes=getattr(args, "weight_cache", 0),
                   payload_limit=args.payload_limit)


def _documents(args, checkpoint):
    text = cli_options.text_options(args)
    with checkpoint.weights() as weights:
        config = weights.config
        context = checkpoint.context(config)
    codec = None
    for line, record in input_rows(args.input, line_bytes=args.line_bytes):
        try:
            if set(record) == {"ids"}:
                value = record["ids"]
                check(isinstance(value, list), "expected an array of token IDs")
                if text.text_bos:
                    check(config.bos is not None, "checkpoint has no BOS token")
                    value = [config.bos, *value]
            elif set(record) == {"text"}:
                if codec is None:
                    codec = text.codec(checkpoint, config)
                check(isinstance(record["text"], str), "expected text")
                value = codec.encode(record["text"], limit=context, bos=text.text_bos)
            else:
                raise InvalidRequest("expected exactly one of ids or text")
        except InvalidRequest as exc:
            raise InvalidRequest(f"calibration line {line}: {exc}") from exc
        yield value


def _store(profile, args, limits):
    receipt = save(profile, args.output, limits=limits)
    emit({"archive": receipt.describe(), "profile": profile.describe(detail=args.details)})


def _calibrate(args, target):
    limits = _bounds(args)
    budget = SamplingLimits(documents=args.documents, tokens=args.tokens, moment_bytes=limits.moment_bytes,
                            cache_bytes=args.kv_budget, chunk=args.chunk)
    checkpoint = LocalCheckpoint(args.checkpoint, ModelOptions(context=args.context, page_size=args.page_size),
                                 _storage(args))
    check(checkpoint.path.is_dir(), "calibration requires a model directory")
    iterator = _documents(args, checkpoint)
    try:
        measured = calibrate(checkpoint.path, iterator, names=args.only or None,
                             storage=checkpoint.storage, options=checkpoint.options, limits=budget)
    finally:
        iterator.close()
    _store(measured, args, limits)


def _info(args, target):
    measured = load(args.profile, expected_sha256=args.profile_sha256, limits=_bounds(args))
    emit(measured.describe(detail=args.details))


def _merge(args, target):
    limits = _bounds(args)
    check(len(args.profiles) >= 2, "provide at least two profiles")
    check(len(args.profiles) <= limits.samples, "too many input profiles", ResourceLimit)
    combined = load(args.profiles[0], limits=limits)
    for path in args.profiles[1:]:
        profile = load(path, limits=limits)
        check(len(combined.samples) + len(profile.samples) <= limits.samples,
              "too many combined samples", ResourceLimit)
        combined = combined.merge(profile)
    _store(combined, args, limits)


def _pack(args, target):
    recipe = Recipe(format=args.format, bits=args.bits, group_size=args.group_size, scale_type=args.scale_type,
                    reorder=args.reorder, symmetric=args.symmetric, clip_steps=args.clip_steps,
                    min_range=args.min_range, zero_radius=args.zero_radius, refinements=args.refinements)
    options = Conversion(only=args.only, exclude=args.exclude, include_head=args.include_head,
                         allow_growth=args.allow_growth, max_shard_bytes=args.shard_bytes,
                         max_rms=args.max_rms, max_error=args.max_error)
    storage = _storage(args)
    limits = _bounds(args)
    check(args.profile or (args.profile_sha256 is None and args.missing == "error"),
          "profile checks require --profile")
    overrides = {"states": args.search_states, "transitions": args.search_transitions,
                 "mask_bytes": args.search_masks}
    configured = {name: value for name, value in overrides.items() if value is not None}
    check(args.target_bytes is not None or (args.max_packed is None and not configured),
          "search options require --target-bytes")
    metadata_only = args.plan and args.target_bytes is None
    check(not metadata_only or args.profile is None, "metadata-only plans cannot use a calibration profile")
    check(metadata_only or args.profile or not recipe.reorder, "--reorder requires --profile for fitting")
    measured = None
    if args.profile:
        measured = load(args.profile, expected_sha256=args.profile_sha256, limits=limits)
    assignment = None
    if args.target_bytes is not None:
        assessed = survey(args.checkpoint, recipe, options=options, storage=storage, calibration=measured,
                          missing=args.missing, max_count=args.max_packed, limits=SearchLimits(**configured))
        assignment = assessed.allocate(args.target_bytes)
        options = assignment.options
    if args.plan:
        layout = preview(args.checkpoint, recipe, options=options, storage=storage)
        result = {"planned": True, "verified": False, "layout": layout.describe()}
    else:
        try:
            if assignment is None:
                output = convert(args.checkpoint, args.output, recipe, options=options, storage=storage,
                                 calibration=measured, missing=args.missing)
            else:
                output = assignment.publish(args.checkpoint, args.output)
        except SafetensorsError as exc:
            raise InvalidModel(f"checkpoint conversion failed: {exc}") from exc
        result = {"planned": False, "verified": True, "directory": str(output.weights.path), **output.describe()}
        if not args.details:
            result.pop("fits")
    if assignment is not None:
        result["survey"] = assessed.describe(details=args.details)
        result["allocation"] = assignment.describe()
    if not args.details:
        result["layout"].pop("projections")
    emit(result)
