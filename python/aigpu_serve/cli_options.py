# SPDX-License-Identifier: Apache-2.0
"""CLI arguments shared by local decoder, evaluation and service commands."""

from __future__ import annotations

import argparse
from pathlib import Path
import re

from .chat import ChatTemplate
from .deployment import (CacheOptions, Deployment, DraftOptions, LocalCheckpoint,
                         NativeDevice, TextOptions)
from .dispatch import DispatchLimits
from .errors import check
from .evaluation import Evaluation
from .geometry import CACHE_DTYPES
from .model import ModelOptions
from .moe import ExpertOptions
from .parallel import Mesh, ParallelOptions, Transport
from .parameters import Storage
from .protocol import ApiLimits
from .scheduler import Limits


def size(value):
    match = re.fullmatch(r"([0-9]{1,18})([KMGT]iB|B)?", value, re.ASCII | re.IGNORECASE)
    if match is None:
        raise argparse.ArgumentTypeError("expected bytes or a size such as 128MiB")
    unit = (match[2] or "B").upper()
    return int(match[1]) << (10 * ("B", "KIB", "MIB", "GIB", "TIB").index(unit))


def token_list(value):
    fields = value.split(",")
    if not all(re.fullmatch(r"[0-9]{1,10}", item) for item in fields):
        raise argparse.ArgumentTypeError("expected comma-separated decimal token IDs")
    return tuple(map(int, fields))


def add_model(parser, *, inference=True, codec_only=False):
    options = ModelOptions()
    storage = Storage()
    parser.add_argument("checkpoint", type=Path, help="local safetensors path or sharded model directory")
    model = parser.add_argument_group("decoder and weights")
    model.add_argument("--micro-context", type=int, help="read SDK micro-model metadata with this context")
    model.add_argument("--context", type=int, help="restrict the checkpoint context in tokens")
    model.add_argument("--read-size", type=size, default=storage.chunk_bytes, help="weight tile target")
    model.add_argument("--allow-unused", action="store_true", help="allow unused tensors in the checkpoint")
    if codec_only:
        return
    model.add_argument("--page-size", type=int, default=options.page_size)
    model.add_argument("--cache-dtype", choices=tuple(CACHE_DTYPES), default=options.cache_dtype)
    model.add_argument("--latent-cache", action="store_true", help="store compressed DeepSeek KV vectors")
    model.add_argument("--weight-cache", type=size, default=storage.cache_bytes, help="decoded weight cache")
    model.add_argument("--output-bytes", type=size, default=storage.output_bytes, help="projection result limit")
    if not inference:
        return
    model.add_argument("--query-tile", type=int, help="host attention query rows per tile")
    model.add_argument("--attention-splits", type=int, help="host attention splits")
    model.add_argument("--expert-chunk", type=int, default=options.expert_chunk)
    model.add_argument("--kv-budget", type=size, default=CacheOptions().byte_limit, help="KV data capacity")
    native = parser.add_argument_group("optional native B2 attention")
    native.add_argument("--native-library", type=Path, help="trusted local libaigpu_flash_native.so")
    native.add_argument("--native-module", type=Path, help="matched local kernel.vxbin")
    native.add_argument("--native-blocks", type=int, help="maximum resident workgroups")
    native.add_argument("--native-partitions", type=int, help="parallel key partitions")
    native.add_argument("--host-staging", type=size, help="host packing limit per call")
    native.add_argument("--device-staging", type=size, help="device allocation limit per call")
    experts = parser.add_argument_group("routed experts")
    mode = experts.add_mutually_exclusive_group()
    mode.add_argument("--native-experts", action="store_true", help="use the native attention session")
    mode.add_argument("--host-experts", type=Path, help="trusted local host gated expert library")
    experts.add_argument("--expert-alignment", type=int, help="packed rows per expert tile")
    experts.add_argument("--expert-cache", type=size, help="retained FP32 expert stacks")
    experts.add_argument("--expert-staging", type=size, help="expert host byte limit per call")
    experts.add_argument("--expert-workers", type=int, help="host expert workers")


def add_text(parser, *, chat=False):
    codec = parser.add_argument_group("tokenization")
    which = codec.add_mutually_exclusive_group()
    which.add_argument("--tokenizer", type=Path, help="override the checkpoint tokenizer.json")
    which.add_argument("--byte-offset", type=int, help="use UTF-8 bytes starting at this vocabulary ID")
    codec.add_argument("--bos", action="store_true", help="prepend BOS to plain text or evaluation inputs")
    if chat:
        codec.add_argument("--template", choices=(*ChatTemplate.formats, "auto"),
                           help="enable a built-in chat format")
        codec.add_argument("--system", help="default system message for chat prompts")


def add_engine(parser):
    scheduler = Limits()
    api = ApiLimits()
    group = parser.add_argument_group("scheduler and KV allocation")
    group.add_argument("--name", help="public model ID, defaults to aigpu")
    group.add_argument("--adapter-manifest", type=Path, help="local PEFT manifest with public model IDs")
    group.add_argument("--pages", type=int, help="request an exact KV page count")
    group.add_argument("--prefix-pages", type=int, default=0, help="limit retained prefix pages")
    group.add_argument("--prefix-index", type=Path, help="operator-owned inventory of verified KV archives")
    group.add_argument("--index-sha256", help="expected prefix index digest")
    group.add_argument("--prefix-saving", type=int, help="minimum tokens saved over the RAM cache")
    group.add_argument("--kv-guard", type=size, default=0, help="reserve bytes from the KV budget")
    group.add_argument("--max-sequences", type=int, default=scheduler.max_sequences)
    group.add_argument("--max-batch", type=int, default=scheduler.max_batch)
    group.add_argument("--token-budget", type=int, default=scheduler.token_budget, help="tokens per round")
    group.add_argument("--prefill-chunk", type=int, default=scheduler.prefill_chunk)
    group.add_argument("--logit-bytes", type=size, default=scheduler.logit_bytes)
    group.add_argument("--max-requests", type=int, help="dispatcher limit, defaults to 256")
    group.add_argument("--batch-delay", type=float, help="coalescing time in seconds, defaults to 0.001")
    group.add_argument("--timeout", type=float, default=api.timeout, help="request deadline in seconds")
    group.add_argument("--audit", action="store_true", help="audit the cache ledger after every step")
    draft = parser.add_argument_group("speculative decoding")
    draft.add_argument("--speculate", type=int, default=0, help="proposal width, uses prompt lookup by default")
    draft.add_argument("--draft", type=Path, help="optional local draft checkpoint with matching token IDs")
    draft.add_argument("--draft-kv-budget", type=size)
    draft.add_argument("--draft-prefix-pages", type=int)
    draft.add_argument("--draft-seed", type=int)
    add_parallel(parser)


def add_parallel(parser):
    group = parser.add_argument_group("logical model parallelism with the host B2 collective library")
    group.add_argument("--tensor-parallel", type=int, help="tensor lanes per expert owner")
    group.add_argument("--expert-parallel", type=int, help="expert owners per pipeline stage")
    group.add_argument("--pipeline-parallel", type=int, help="contiguous stages")
    group.add_argument("--rank-order", type=token_list, help="world rank permutation in stage/owner/lane order")
    group.add_argument("--stage-lengths", type=token_list, help="layer count in each pipeline stage")
    group.add_argument("--microbatches", type=int, help="maximum wavefront parts")
    group.add_argument("--ccl-library", type=Path, help="explicit trusted B2 host collective shared library")
    group.add_argument("--ccl-rank-bytes", type=size, help="collective budget per rank")
    group.add_argument("--ccl-total-bytes", type=size, help="collective budget per group")
    group.add_argument("--ccl-plan-cache", type=int, help="maximum retained collective plans")
    group.add_argument("--rank-resident-bytes", type=size, help="check logical FP32 rank placement capacity")
    group.add_argument("--verify-ccl", action="store_true", help="check compiled plans and replicated results")


def add_input(parser, *, messages=False):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--ids", type=token_list, help="raw comma-separated token IDs, no tokenizer")
    source.add_argument("--prompt", help="plain text input")
    if messages:
        source.add_argument("--messages", type=Path, help="JSON file containing a messages array in an object")


def add_sampling(parser, *, beam=False):
    sampling = parser.add_argument_group("generation")
    sampling.add_argument("--max-tokens", type=int, default=16)
    sampling.add_argument("--min-tokens", type=int, default=0)
    sampling.add_argument("--temperature", type=float, default=1. if beam else 0.)
    if beam:
        parser.set_defaults(seed=0, stop=None)
    else:
        sampling.add_argument("--seed", type=int, default=0)
    sampling.add_argument("--top-k", type=int, default=0)
    sampling.add_argument("--top-p", type=float, default=1.)
    sampling.add_argument("--min-p", type=float, default=0.)
    sampling.add_argument("--logprobs", type=int, help="include chosen scores and this many alternatives")
    sampling.add_argument("--repetition-penalty", type=float, default=1.)
    sampling.add_argument("--no-repeat-ngram-size", type=int, default=0)
    sampling.add_argument("--stop-ids", type=token_list, help="comma-separated single-token stops")
    if not beam:
        sampling.add_argument("--stop", action="append", help="decoded stop string, repeatable")
    sampling.add_argument("--guided-choice", action="append", help="allowed completion string, repeatable")
    sampling.add_argument("--guided-regex", help="full-match pattern constraining the generated text")
    sampling.add_argument("--json-schema", type=Path, help="local JSON schema for structured output")
    sampling.add_argument("--stream", action="store_true", help="flush each generated JSON record")


def add_evaluation(parser, *, score=True, ranking=True):
    defaults = Evaluation()
    parser.add_argument("--chunk", type=int, default=defaults.chunk, help="maximum input rows per forward")
    parser.add_argument("--token-limit", type=int, default=defaults.token_limit)
    if score:
        parser.add_argument("--stride", type=int, help="targets per sliding context window")
        parser.add_argument("--top", type=int, default=0, help="alternative token scores in each example")
        parser.add_argument("--examples", type=int, default=0, help="number of target predictions to include")
    if ranking:
        parser.add_argument("--length-penalty", type=float, default=0.,
                            help="divide total log probability by length raised to this power")


def add_jsonl(parser):
    parser.add_argument("input", type=Path, help="JSON lines file or - for stdin")
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--line-bytes", type=size, default=1 << 20)


def add_http(parser):
    http = parser.add_argument_group("loopback HTTP listener")
    http.add_argument("--listen", default="127.0.0.1", help="numeric loopback IP address")
    http.add_argument("--port", type=int, default=8000, help="use 0 for an ephemeral port")
    http.add_argument("--api-key-env", help="name of an environment variable with the bearer key")
    http.add_argument("--clients", type=int, default=64)
    http.add_argument("--io-timeout", type=float, default=15.)
    http.add_argument("--heartbeat", type=float, default=10., help="SSE keepalive interval")
    http.add_argument("--no-metrics", action="store_true")
    http.add_argument("--grace", type=float, default=2., help="allow these seconds to finish active requests")


def _given(args, names):
    return {keyword: getattr(args, flag) for flag, keyword in names.items()
            if getattr(args, flag, None) is not None}


def checkpoint(args):
    model_flags = ("page_size", "cache_dtype", "latent_cache", "context", "query_tile",
                   "attention_splits", "expert_chunk")
    opts = ModelOptions(**_given(args, {key: key for key in model_flags}))
    storage = Storage(chunk_bytes=args.read_size, strict=not args.allow_unused,
                      **_given(args, {"weight_cache": "cache_bytes", "output_bytes": "output_bytes"}))
    native = _given(args, {"native_library": "library", "native_module": "module",
                           "native_blocks": "blocks", "native_partitions": "partitions",
                           "host_staging": "host_bytes", "device_staging": "device_bytes"})
    if native:
        check("library" in native and "module" in native, "supply both --native-library and --native-module")
        check(args.query_tile is None and args.attention_splits is None,
              "use --native-partitions with native attention instead of host tiling options")
    device = NativeDevice(**native) if native else None
    settings = _given(args, {"host_experts": "library", "expert_alignment": "alignment",
                             "expert_cache": "cache_bytes", "expert_staging": "host_bytes",
                             "expert_workers": "workers"})
    if getattr(args, "native_experts", False) or "library" in settings:
        experts = ExpertOptions(**settings)
    else:
        check(not settings, "expert settings require --native-experts or --host-experts")
        experts = None
    return LocalCheckpoint(args.checkpoint, opts, storage, args.micro_context, device, experts)


def text_options(args):
    return TextOptions(args.tokenizer, args.byte_offset, getattr(args, "template", None),
                       args.bos, getattr(args, "system", None))


def parallel_options(args):
    mesh_options = _given(args, {"tensor_parallel": "tensor", "expert_parallel": "expert",
                                 "pipeline_parallel": "pipeline"})
    config = _given(args, {"stage_lengths": "stage_lengths", "microbatches": "microbatches",
                           "ccl_library": "library", "rank_resident_bytes": "rank_resident_bytes"})
    limits = _given(args, {"ccl_rank_bytes": "rank_bytes", "ccl_total_bytes": "total_bytes",
                           "ccl_plan_cache": "plans"})
    if not mesh_options:
        check(not config and not limits and args.rank_order is None and not args.verify_ccl,
              "set a parallel rank count to enable the collective execution options")
        return None
    mesh = Mesh(**mesh_options, ordering=args.rank_order)
    transport = Transport(**limits, verify_plans=args.verify_ccl, check_replicas=args.verify_ccl)
    return ParallelOptions(mesh=mesh, transport=transport, **config)


def deployment(args, target):
    from .prefill import CatalogSource
    catalog = None
    if args.prefix_index is not None:
        saving = args.prefix_saving if args.prefix_saving is not None else 1
        catalog = CatalogSource(args.prefix_index, args.index_sha256, saving)
    else:
        check(args.index_sha256 is None and args.prefix_saving is None,
              "--index-sha256 and --prefix-saving require --prefix-index")
    limits = Limits(max_sequences=args.max_sequences, max_batch=args.max_batch, token_budget=args.token_budget,
                    prefill_chunk=args.prefill_chunk, logit_bytes=args.logit_bytes, speculation=args.speculate)
    cache = CacheOptions(args.kv_budget, args.pages, args.prefix_pages, args.kv_guard)
    dispatch = DispatchLimits(**_given(args, {"max_requests": "max_requests", "batch_delay": "batch_delay"}))
    draft = None
    extra = _given(args, {"draft_kv_budget": "cache_bytes", "draft_prefix_pages": "prefix_pages",
                          "draft_seed": "seed"})
    if args.draft is not None:
        opts = ModelOptions(page_size=target.options.page_size, cache_dtype=target.options.cache_dtype,
                            context=target.options.context)
        source = LocalCheckpoint(args.draft, opts, target.storage, target.micro_context)
        draft = DraftOptions(source, **extra)
    else:
        check(not extra, "draft options require --draft")
    name = args.name if args.name is not None else "aigpu"
    return Deployment(target, name=name, cache=cache, scheduler=limits, dispatch=dispatch,
                      parallel=parallel_options(args),
                      api=ApiLimits(timeout=args.timeout), text=text_options(args), draft=draft, audit=args.audit,
                      adapter_manifest=args.adapter_manifest, prefix_catalog=catalog)


def evaluation(args):
    return Evaluation(chunk=args.chunk, stride=getattr(args, "stride", None),
                      top=getattr(args, "top", 0), example_tokens=getattr(args, "examples", 0),
                      cache_bytes=args.kv_budget, length_penalty=getattr(args, "length_penalty", 0.),
                      token_limit=args.token_limit, bos=args.bos)
