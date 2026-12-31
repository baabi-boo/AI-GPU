# SPDX-License-Identifier: Apache-2.0
"""Replay the evaluation document format against a pair of checkpoints."""

from __future__ import annotations

from contextlib import closing
from dataclasses import fields, replace
import hashlib
from pathlib import Path
import struct

from ..cli_options import size, text_options
from ..errors import InvalidRequest, check, identifier
from ..evaluation import Evaluation, Evaluator, emit, input_rows
from .corpus import CompareOptions, Document, compare
from .criteria import Criteria


def add_comparison(add):
    parser = add("compare", "Compare a host reference with a second decoder on JSONL documents", _run)
    parser.add_argument("candidate", type=Path, help="checkpoint to evaluate with selected execution options")
    parser.add_argument("input", type=Path, help="evaluation documents in JSONL, or '-' for stdin")
    parser.add_argument("--ids-only", action="store_true", help="expect token arrays and bypass tokenization")
    parser.add_argument("--line-bytes", type=size, default=1 << 20)
    parser.add_argument("--token-limit", type=int, default=Evaluation().token_limit, help="tokens per document")
    defaults = CompareOptions()
    parser.add_argument("--top", type=int, default=defaults.top, help="compare top-k token sets")
    parser.add_argument("--chunk", type=int, default=defaults.chunk, help="maximum rows per score tile")
    parser.add_argument("--stride", type=int, help="context advance per window")
    parser.add_argument("--examples", type=int, default=defaults.examples, help="retain the highest KL positions")
    parser.add_argument("--documents", type=int, default=defaults.documents, help="maximum corpus records")
    parser.add_argument("--tokens", type=int, default=defaults.tokens, help="maximum corpus input tokens")
    parser.add_argument("--forwarded", type=int, default=defaults.forwarded, help="input and replay token cap")
    parser.add_argument("--row-bytes", type=size, default=defaults.row_bytes, help="comparison array budget")
    group = parser.add_argument_group("optional inclusive quality limits (exit 3 on a violation)")
    group.add_argument("--min-targets", type=int, help="minimum total scored tokens")
    group.add_argument("--min-agreement", type=float, help="minimum greedy agreement fraction")
    group.add_argument("--min-top-overlap", type=float, help="minimum average top-k overlap fraction")
    group.add_argument("--max-mean-kl", type=float, help="mean reference to candidate KL divergence in nats")
    group.add_argument("--max-single-kl", type=float, help="worst reference to candidate KL in nats")
    group.add_argument("--max-mean-js", type=float, help="mean Jensen-Shannon divergence in nats")
    group.add_argument("--max-mean-variation", type=float, help="mean total variation distance")
    group.add_argument("--max-nll-delta", type=float, help="maximum average loss increase in nats")
    group.add_argument("--max-logit-rms", type=float, help="maximum RMS logit error")
    group.add_argument("--max-logit-error", type=float, help="maximum absolute logit error")


def _documents(args, evaluator, digest):
    with closing(input_rows(args.input, line_bytes=args.line_bytes)) as rows:
        for line, row in rows:
            try:
                check("document" in row and row.keys() <= {"document", "id", "prefix"},
                      "expected an evaluation document with optional prefix and id")
                if "id" in row:
                    identifier(row["id"], "example ID")
                ids = evaluator.sequence(row["document"], prefix=True)
                doc = Document(ids, row.get("prefix", 1))
                check(doc.prefix < len(ids), "document contains no scoreable targets")
            except InvalidRequest as exc:
                raise InvalidRequest(f"comparison line {line}: {exc}") from exc
            digest.update(struct.pack("<QQ", doc.prefix, len(ids)))
            for start in range(0, len(ids), 256):
                block = ids[start:start + 256]
                digest.update(struct.pack(f"<{len(block)}Q", *block))
            yield doc


def _run(args, target):
    criteria = Criteria(**{field.name: getattr(args, field.name) for field in fields(Criteria)})
    options = CompareOptions(top=args.top, examples=args.examples, chunk=args.chunk, context=args.context,
                             stride=args.stride, cache_bytes=args.kv_budget, row_bytes=args.row_bytes,
                             tokens=args.tokens, forwarded=args.forwarded, documents=args.documents)
    evaluation = Evaluation(bos=args.bos, token_limit=args.token_limit)
    check(not args.ids_only or (args.byte_offset is None and args.tokenizer is None),
          "raw comparison IDs bypass tokenizer options")
    candidate = replace(target, path=args.candidate)
    baseline = replace(target, options=replace(target.options, cache_dtype="f32", latent_cache=False),
                       device=None, experts=None)
    digest = hashlib.sha256(b"aigpu-serve-comparison-v1\0")
    with baseline.open() as first, candidate.open() as second:
        codec = None if args.ids_only else text_options(args).codec(baseline, first.config)
        evaluator = Evaluator(first, codec=codec, options=evaluation)
        with closing(_documents(args, evaluator, digest)) as corpus:
            report = compare(first, second, corpus, options=options)
        result = report.describe()
        result["corpus_sha256"] = digest.hexdigest()
        result["reference"] = {"backend": baseline.backend, "cache": first.options.cache_dtype}
        result["candidate"] = {"backend": candidate.backend, "cache": second.options.cache_dtype,
                               "latent_cache": second.options.latent_cache}
        if candidate.device is not None:
            result["candidate"]["attention_calls"] = second.attention.calls
    decision = criteria.decide(report.summary)
    emit({**result, "decision": decision.describe()})
    return 3 if decision.passed is False else 0
