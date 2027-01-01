# SPDX-License-Identifier: Apache-2.0
"""Local text, raw token and JSONL entry points for paged beam search."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

from .. import cli_options
from ..adapters.manifest import model_id
from ..deployment import CacheOptions, Deployment
from ..errors import InvalidRequest, ResourceLimit, ServingError, check, state
from ..evaluation import emit, input_rows
from ..protocol import ApiLimits
from ..scheduler import Limits
from .policy import BeamOptions
from .search import BeamSearch


def add_search(parser):
    policy = BeamOptions()
    search = parser.add_argument_group("beam search")
    search.add_argument("--width", type=int, default=policy.width, help="maximum live continuations")
    search.add_argument("--results", type=int, default=policy.results, help="maximum ranked results")
    search.add_argument("--length-penalty", type=float, default=policy.length_penalty,
                        help="divide path log probability by generated length raised to this power")
    search.add_argument("--stopping", choices=("bound", "enough", "never"), default=policy.stopping)
    search.add_argument("--prefill-chunk", type=int, default=policy.prefill_chunk)
    search.add_argument("--decode-batch", type=int, default=policy.decode_batch,
                        help="maximum paths per decoder call")
    search.add_argument("--score-bytes", type=cli_options.size, default=policy.score_bytes)
    search.add_argument("--history-items", type=int, default=policy.history_items)
    search.add_argument("--timeout", type=float, default=ApiLimits().timeout, help="seconds per search")
    search.add_argument("--audit", action="store_true", help="verify cache and history after each round")
    search.add_argument("--name", default="aigpu", help="public base model ID")
    search.add_argument("--adapter-manifest", type=Path, help="local PEFT catalog with public model IDs")
    cli_options.add_parallel(parser)


def _overrides(policy, fields):
    check(isinstance(fields, dict), "search must be an object")
    check(fields.keys() <= {"width", "results", "length_penalty", "stopping"},
          "unknown beam search field")
    updated = replace(policy, **fields)
    check(updated.width <= policy.width and updated.results <= policy.results,
          "search exceeds the configured beam or result limit", ResourceLimit)
    return updated


def _decode(codec, ids, limit):
    decoder = codec.decoder(max_tokens=max(1, len(ids)), max_bytes=max(1, limit))
    parts = [decoder.push(token) for token in ids]
    parts.append(decoder.finish())
    check(decoder.written <= limit, "combined beam output too large", ResourceLimit)
    return "".join(parts), decoder.written


def _paths(result, codec, scores, limit):
    """Bound the combined text bytes, even when several beams have long common prefixes."""
    records = []
    for rank, path in enumerate(result.items):
        row = {
            "index": rank, "score": path.score, "logprob": path.logprob, "tokens": path.tokens,
            "finish_reason": path.finish, "scored_tokens": len(path.choices),
            "stop_tokens": path.stop_tokens, "parents": path.parents,
        }
        if codec is not None:
            row["text"], size = _decode(codec, path.tokens, limit)
            limit -= size
        if scores:
            row["scores"] = [choice.as_record() for choice in path.choices]
        records.append(row)
    return records


def _budget(job, options, scores, limits):
    count = job.sampling.max_tokens * options.results
    check(count <= limits.total_tokens, "combined result token budget exceeded", ResourceLimit)
    if scores:
        entries = count * (1 + job.sampling.top_logprobs)
        check(entries <= limits.score_entries, "combined result score budget exceeded", ResourceLimit)
    filters = job.sampling.filters
    if filters.greedy:
        check(not filters.top_k and filters.top_p == 1 and not filters.min_p,
              "temperature zero disables top-k, top-p and min-p filters")


class _Runner:
    def __init__(self, model, models, app, options, raw):
        self.model = model
        self.models = models
        self.app = app
        self.options = options
        self.endpoint = None if raw else app.endpoint(model.config, models=models)

    def complete(self, body, *, output=emit):
        """Compile one local text or chat record. A search owns the sole prompt."""
        state(self.endpoint is not None, "text processing requires an endpoint")
        data = dict(body)
        options = _overrides(self.options, data.pop("search", {}))
        data.setdefault("model", self.app.name)
        check(not data.get("echo"), "beam search cannot echo the prompt")
        check(not data.get("priority"), "beam-batch processes records in input order")
        plan = self.endpoint.plan(data, chat="messages" in data)
        check(len(plan.jobs) == 1, "use one prompt and n=1, set search.results for ranked paths")
        check(not plan.stops, "beam search uses stop_token_ids instead of decoded string stops")
        return self.run(plan.jobs[0], plan.model, logprobs=plan.logprobs, stream=plan.streaming,
                        options=options, output=output)

    def run(self, job, name, *, logprobs, stream, options=None, output=emit):
        """Emit only irrevocable best-path deltas, then return the complete ranking."""
        options = self.options if options is None else options
        limits = self.app.api
        _budget(job, options, logprobs, limits)
        codec = self.endpoint.codec if self.endpoint is not None else None
        bank = self.models.bank if self.models is not None else None
        with BeamSearch(self.model, job, options, adapters=bank) as search:
            if stream:
                chunks = self._stream(search, codec, limits, output)
            result = search.finish()
            revisions = [asdict(entry) for entry in search.revisions]
        paths = _paths(result, codec, logprobs, limits.output_bytes)
        if stream and codec is not None:
            state(chunks == paths[0]["text"], "stream does not match best path")
        response = {
            "type": "result", "model": name, "choices": paths, "early": result.early,
            "usage": asdict(result.usage), "reservation": asdict(result.reservation),
            "search": {"width": options.width, "results": options.results,
                       "length_penalty": options.length_penalty, "stopping": options.stopping},
        }
        if revisions:
            response["adapters"] = revisions
        if self.app.parallel is not None or self.app.checkpoint.experts is not None:
            response["model_counters"] = self.model.counters()
        return response

    @staticmethod
    def _stream(search, codec, limits, output):
        decoder = None
        if codec is not None:
            decoder = codec.decoder(max_tokens=search.request.sampling.max_tokens,
                                    max_bytes=limits.output_bytes)
        chunks = []
        while not search.done:
            step = search.step()
            part = {"type": "delta", "round": step.round, "tokens": step.tokens,
                    "active": step.active, "finalized": step.finalized}
            if decoder is not None:
                piece = "".join(decoder.push(token) for token in step.tokens)
                if search.done:
                    piece += decoder.finish()
                part["text"] = piece
                chunks.append(piece)
            output(part)
        return "".join(chunks)


@contextmanager
def command(args, target, *, raw=False):
    options = BeamOptions(width=args.width, results=args.results, length_penalty=args.length_penalty,
                          stopping=args.stopping, prefill_chunk=args.prefill_chunk, decode_batch=args.decode_batch,
                          kv_bytes=args.kv_budget, score_bytes=args.score_bytes,
                          history_items=args.history_items, audit=args.audit)
    # The parallel layout accounts for retained rollback pages as well
    # as live beams. Each search still allocates only its reservation.
    app = Deployment(
        target, name=model_id(args.name), text=cli_options.text_options(args),
        api=ApiLimits(timeout=args.timeout), cache=CacheOptions(byte_limit=options.kv_bytes),
        scheduler=Limits(max_sequences=2 * options.width), parallel=cli_options.parallel_options(args),
        adapter_manifest=args.adapter_manifest)
    with app.decoder() as (model, models):
        yield _Runner(model, models, app, options, raw)


def run_corpus(args, target):
    """Share weights and guidance across input lines, never live cache state."""
    completed = failed = 0
    totals = {"prompt_tokens": 0, "forwarded_tokens": 0, "scored_rows": 0, "calls": 0,
              "forks": 0, "copied_pages": 0}
    peak = 0
    with command(args, target) as runner:
        for line, body in input_rows(args.input, line_bytes=args.line_bytes, max_rows=args.max_rows):
            def output(event):
                emit({"line": line, **event})

            try:
                if "seed" in body:
                    raise InvalidRequest("beam search is deterministic and does not accept a seed")
                if "stream_options" in body:
                    raise InvalidRequest("beam-batch always reports usage and excludes stream_options")
                result = runner.complete(body, output=output)
            except ServingError as exc:
                # A decoder or backend fault can poison later requests.
                if not args.keep_going or exc.status >= 500:
                    raise
                output({"type": "error", "error": exc.as_record()})
                failed += 1
                continue
            output(result)
            completed += 1
            for key in totals:
                totals[key] += result["usage"][key]
            peak = max(peak, result["usage"]["peak_pages"])
    emit({"type": "summary", "completed": completed, "failed": failed, "usage": totals,
          "peak_pages": peak})
    return int(failed > 0)
