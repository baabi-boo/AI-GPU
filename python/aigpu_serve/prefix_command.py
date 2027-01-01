# SPDX-License-Identifier: Apache-2.0
"""Local, opt-in prompt handoff commands. All file paths are operator inputs."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from . import cli_options
from .deployment import CacheOptions, Deployment
from .errors import check
from .evaluation import emit
from .kv_io import TransferLimits, open_archive
from .prefill import CatalogLimits, PrefillOptions, PrefillWorker, PrefixCatalog, Ticket
from .protocol import ApiLimits
from .requests import Request
from .sampling import Sampling


def _bounds(parser, *, verify=False):
    group = parser.add_argument_group("local KV transfer")
    group.add_argument("--archive-bytes", type=cli_options.size, help="maximum KV file size")
    if verify:
        group.add_argument("--prefix-sha256", help="expected KV record digest from a trusted producer")
    return group


def add_commands(commands, add, generate):
    from .prefix_plan.command import add_plan
    add_plan(commands)
    _bounds(generate, verify=True).add_argument(
        "--prefix-archive", type=Path, help="local prefix file for this generation only")

    inspect = commands.add_parser("prefix-info", help="verify a local prompt archive without a decoder",
                                  allow_abbrev=False)
    inspect.add_argument("archive", type=Path)
    _bounds(inspect, verify=True)
    inspect.set_defaults(run=inspect_archive, needs_model=False)

    index = commands.add_parser("prefix-index", help="verify archives and create or check a prefix catalog",
                                allow_abbrev=False)
    index.add_argument("index", type=Path, help="inventory beside its archived prompts")
    index.add_argument("files", nargs="*", help="simple filenames relative to the inventory directory")
    index.add_argument("--verify", action="store_true", help="read an existing index and all of its archives")
    index.add_argument("--index-sha256", help="expected index digest for verification")
    index.add_argument("--durable", action="store_true", help="sync new inventory and directory")
    index.add_argument("--total-bytes", type=cli_options.size, default=CatalogLimits().archive_bytes,
                       help="combined transfer budget for the entire inventory")
    index.set_defaults(run=index_archives, needs_model=False)

    parser = add("prefill", "Save attention state for a prompt prefix", prefill, chat=True)
    cli_options.add_input(parser, messages=True)
    parser.add_argument("--output", type=Path, required=True, help="create this new prefix file")
    parser.add_argument("--name", default="aigpu", help="base model ID")
    parser.add_argument("--adapter-manifest", type=Path, help="local adapter catalog")
    parser.add_argument("--variant", help="select a public model ID from the catalog")
    _bounds(parser)
    options = PrefillOptions()
    controls = parser.add_argument_group("prompt processing")
    controls.add_argument("--pages", type=int, help="exact KV capacity in pages")
    controls.add_argument("--kv-guard", type=cli_options.size, default=0, help="KV bytes to hold in reserve")
    controls.add_argument("--prefill-chunk", type=int, default=options.chunk, help="maximum rows per forward")
    controls.add_argument("--timeout", type=float, default=ApiLimits().timeout, help="compute deadline in seconds")
    controls.add_argument("--audit", action="store_true", help="audit each cache transaction")
    controls.add_argument("--leave", type=int, default=1, help="omit this many trailing input tokens")
    controls.add_argument("--compression", type=int, default=0, help="zlib level 0 to 9 per page")
    controls.add_argument("--durable", action="store_true", help="sync file and containing directory")


def _limits(args):
    return TransferLimits() if args.archive_bytes is None else TransferLimits(wire_bytes=args.archive_bytes)


def inspect_archive(args, target):
    """Read and verify every page. Keep prompt IDs out of diagnostic output."""
    with open_archive(args.archive, limits=_limits(args), expected_digest=args.prefix_sha256) as reader:
        emit(reader.verify().as_record())


def index_archives(args, target):
    limits = CatalogLimits(archive_bytes=args.total_bytes)
    if args.verify:
        check(not args.files and not args.durable, "verification takes no filenames or publication options")
        result = PrefixCatalog.open(args.index, limits=limits, expected_digest=args.index_sha256)
    else:
        check(args.index_sha256 is None, "--index-sha256 requires --verify")
        check(args.files, "supply filenames or use --verify")
        result = PrefixCatalog.build(args.index.parent, args.files, limits=limits)
        result.write(args.index, durable=args.durable)
    emit(result.summary())


def generation_prefix(args, app):
    """Pin the prefix before opening a model and check it again at admission."""
    if args.prefix_archive is None:
        check(args.prefix_sha256 is None and args.archive_bytes is None,
              "--prefix-sha256 and --archive-bytes require --prefix-archive")
        return None, None
    check(app.prefix_catalog is None, "choose either --prefix-index or --prefix-archive")
    check(app.parallel is None and app.checkpoint.experts is None,
          "prefix transfer requires a local decoder")
    limits = _limits(args)
    ticket = Ticket.reopen(args.prefix_archive, expected_digest=args.prefix_sha256, limits=limits)
    return ticket, limits


def _job(args, app, model, models):
    from .cli import _messages

    if args.ids is not None:
        selection = models.resolve(args.variant) if args.variant is not None else None
        return Request("prefill", args.ids, Sampling(max_tokens=1), timeout=args.timeout, adapter=selection)
    # Use the same tokenization and model selection as generation. A
    # one-token request needs room for exactly the supplied prompt.
    endpoint = app.endpoint(model.config, models=models)
    chat = args.messages is not None
    body = {"model": args.variant if args.variant is not None else app.name, "max_tokens": 1}
    if chat:
        body["messages"] = _messages(args)
    else:
        body["prompt"] = args.prompt
    job, = endpoint.plan(body, chat=chat).jobs
    return job


def prefill(args, target):
    from .cli import _input_options, _raw

    _input_options(args)
    if args.ids is not None:
        _raw(args)
    check(target.experts is None, "prefix transfer requires a local decoder")
    check(args.variant is None or args.adapter_manifest is not None, "--variant requires --adapter-manifest")
    options = PrefillOptions(chunk=args.prefill_chunk, batch=1, max_requests=1,
                             token_budget=args.prefill_chunk, compression=args.compression, audit=args.audit)
    limits = _limits(args)
    cache = CacheOptions(args.kv_budget, args.pages, guard_bytes=args.kv_guard)
    app = Deployment(target, args.name, cache, api=ApiLimits(timeout=args.timeout),
                     text=cli_options.text_options(args), adapter_manifest=args.adapter_manifest)
    with app.decoder() as (model, models):
        job = _job(args, app, model, models)
        capacity = cache.plan(model.geometry, model.context, 1)
        with PrefillWorker(model, pages=capacity.pages, options=options,
                           byte_limit=capacity.resident_bytes, limits=limits,
                           adapters=models.bank if models else None) as worker:
            with worker.prepare([job], leave=args.leave) as batch:
                ticket = batch.save(job.name, args.output, durable=args.durable)
                emit({"ticket": ticket.as_record(), "prefill": asdict(batch.stats),
                      "prompt_tokens": len(job.prompt), "pages": batch[job.name].pages,
                      "backend": worker.identity.backend})
