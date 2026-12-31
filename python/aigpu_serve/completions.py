# SPDX-License-Identifier: Apache-2.0
"""Shared token accounting for complete responses and streaming deltas."""

from __future__ import annotations

from dataclasses import dataclass
import time

from .dispatch import Cancelled, Dispatcher
from .engine import DeadlineExceeded
from .errors import InvalidModel, ResourceLimit, check, number, state
from .protocol import Completion, Endpoint, encode_json
from .stream_text import TextDelta, TextStream


@dataclass(frozen=True, slots=True)
class Piece:
    index: int
    delta: TextDelta
    first: bool
    finish: str | None


class _Answer:
    def __init__(self, endpoint, plan, index):
        opts = plan.jobs[index].sampling
        self.index = index
        self.echo = plan.prompts[index // plan.samples].echo
        self.text = TextStream(endpoint.codec, stops=plan.stops or None, max_tokens=opts.max_tokens,
                               max_bytes=endpoint.limits.output_bytes, logprobs=plan.logprobs,
                               max_scores=endpoint.limits.score_entries)
        self.sequence = 0
        self.parts = []
        self.scores = []
        self.finish = None
        self.usage = None
        self.sent = False
        self.published = 0
        self.consumed = 0

    def accept(self, event, stream):
        state(self.usage is None and self.sequence == event.sequence, "out-of-order engine event")
        self.sequence += 1
        self.published += len(event.choices)
        if event.done:
            state(event.usage is not None and event.usage.visible_tokens == self.published,
                  "invalid completion token accounting")
            self.usage = event.usage
        if self.finish is not None:
            # A decoded stop can complete a choice while the producer is
            # already executing another step. Drain its remaining events.
            return None
        if event.error:
            raise event.error
        if event.done and event.finish not in ("stop", "length"):
            raise Cancelled("request cancelled before completion")
        delta = self.text.push(event.choices, final=event.done)
        if delta.stop is not None:
            self.consumed = self.text.decoder.count
            self.finish = "stop"
            if not event.done:
                stream.cancel(event.name)
        elif event.done:
            self.consumed = event.usage.completion_tokens
            self.finish = event.finish
        if not delta.text and not delta.scores and self.finish is None:
            return None
        first = not self.sent
        self.sent = True
        if first and self.echo:
            delta = TextDelta(self.echo + delta.text, delta.scores, delta.stop)
        return Piece(self.index, delta, first, self.finish)

    def accumulate(self, piece):
        self.parts.append(piece.delta.text)
        self.scores.extend(piece.delta.scores)

    def result(self):
        state(self.finish is not None and self.usage is not None, "missing answer")
        return Piece(self.index, TextDelta("".join(self.parts), tuple(self.scores), self.text.stop),
                     True, self.finish)


class Responses:
    """Map an atomic group of engine requests into one API response."""

    def __init__(self, endpoint, plan):
        check(isinstance(endpoint, Endpoint) and isinstance(plan, Completion), "expected a completion plan")
        self.endpoint = endpoint
        self.plan = plan
        self._answers = {job.name: _Answer(endpoint, plan, i) for i, job in enumerate(plan.jobs)}
        self._content_bytes = 0
        self._collecting = False

    def _consume(self, stream, *, heartbeat=None, deadline=None):
        state(not self._collecting, "completion already consumed")
        self._collecting = True
        if deadline is None:
            deadline = time.monotonic() + self.plan.timeout
        if heartbeat is not None:
            heartbeat = number(heartbeat, "heartbeat", .001, 3600.)
        state(stream.names == tuple(self._answers), "response group mismatch")
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DeadlineExceeded("completion deadline exceeded")
            try:
                event = stream.read(remaining if heartbeat is None else min(remaining, heartbeat))
            except StopIteration:
                break
            if event is None:
                if heartbeat is not None:
                    yield None
                continue
            state(event.name in self._answers, "response for unknown request")
            piece = self._answers[event.name].accept(event, stream)
            if piece is not None:
                self._content_bytes += len(piece.delta.text.encode())
                check(self._content_bytes <= self.endpoint.limits.output_bytes, "completion too large",
                      ResourceLimit)
                yield piece
        state(all(a.usage is not None and a.finish for a in self._answers.values()),
              "incomplete response stream")

    def _choice(self, piece, *, stream):
        delta = piece.delta
        result = {"index": piece.index, "finish_reason": piece.finish, "logprobs": None}
        if self.plan.chat:
            message = {}
            if piece.first:
                message["role"] = "assistant"
            if delta.text or not stream or piece.first:
                message["content"] = delta.text
            result["delta" if stream else "message"] = message
            if self.plan.logprobs:
                result["logprobs"] = delta.chat_scores(self.endpoint.codec)
        else:
            result["text"] = delta.text
            if self.plan.logprobs:
                result["logprobs"] = delta.legacy_scores(self.endpoint.codec)
        return result

    def usage(self):
        answers = tuple(self._answers.values())
        state(all(a.usage is not None for a in answers), "usage unavailable until completion")
        # Client prompt tokens count once per input. Each independent
        # sample has its own KV reservation and can see a different hit.
        prompt = sum(len(p.ids) for p in self.plan.prompts)
        cached = sum(a.usage.cached_tokens for a in answers[::self.plan.samples])
        generated = sum(a.consumed for a in answers)
        return {"prompt_tokens": prompt, "completion_tokens": generated,
                "total_tokens": prompt + generated,
                "prompt_tokens_details": {"cached_tokens": cached}}

    def _limit(self, response):
        check(len(encode_json(response)) <= self.endpoint.limits.output_bytes,
              "serialized response too large", ResourceLimit)
        return response

    def collect(self, stream, *, deadline=None):
        ordered = tuple(self._answers.values())
        for piece in self._consume(stream, deadline=deadline):
            ordered[piece.index].accumulate(piece)
        result = self.plan.base()
        result["choices"] = [self._choice(a.result(), stream=False) for a in ordered]
        result["usage"] = self.usage()
        return self._limit(result)

    def chunks(self, stream, *, heartbeat=None, deadline=None):
        """Yield response objects in production order, or None for an idle tick."""
        total = 0
        for piece in self._consume(stream, heartbeat=heartbeat, deadline=deadline):
            if piece is None:
                yield None
                continue
            result = self.plan.base(chunk=True)
            result["choices"] = [self._choice(piece, stream=True)]
            if self.plan.include_usage:
                result["usage"] = None
            total += len(encode_json(result))
            check(total <= self.endpoint.limits.output_bytes, "serialized stream too large", ResourceLimit)
            yield result
        if self.plan.include_usage:
            summary = {**self.plan.base(chunk=True), "choices": [], "usage": self.usage()}
            check(total + len(encode_json(summary)) <= self.endpoint.limits.output_bytes,
                  "serialized stream too large", ResourceLimit)
            yield summary


class Completions:
    """Transport-independent entry point for a single loaded model."""

    def __init__(self, endpoint, dispatcher):
        check(isinstance(endpoint, Endpoint) and isinstance(dispatcher, Dispatcher),
              "expected an endpoint and dispatcher")
        check(endpoint.codec.vocab == dispatcher.vocab and endpoint.context <= dispatcher.context,
              "model and endpoint dimensions disagree", InvalidModel)
        check(endpoint.models is None or dispatcher.serves_adapters(endpoint.models.bank),
              "endpoint and model worker must share the same adapter bank", InvalidModel)
        self.endpoint = endpoint
        self.dispatcher = dispatcher

    def start(self, body, *, chat=False, prefix=None):
        """Reserve work, optionally attaching one trusted prefix to all choices.

        The ticket belongs to the application. It is never parsed from the body.
        """
        plan = self.endpoint.plan(body, chat=chat)
        return Exchange(self, plan, prefix=prefix)

    def reload_adapters(self):
        """Reload only the local manifest configured at deployment time."""
        check(self.endpoint.models is not None, "no configured adapter manifest")
        return self.endpoint.models.reload()

    def complete(self, body, *, chat=False, prefix=None):
        plan = self.endpoint.plan(body, chat=chat)
        check(not plan.streaming, "streaming request requires the streaming interface")
        with Exchange(self, plan, prefix=prefix) as call:
            return call.response()

    def stream(self, body, *, chat=False, heartbeat=None, prefix=None):
        plan = self.endpoint.plan(body, chat=chat)
        check(plan.streaming, "request does not enable streaming")
        with Exchange(self, plan, prefix=prefix) as call:
            yield from call.chunks(heartbeat=heartbeat)


class Exchange:
    """Bind one response accumulator and one request group until client completion."""

    def __init__(self, service, plan, *, prefix=None):
        self.plan = plan
        self._responses = Responses(service.endpoint, plan)
        self._deadline = time.monotonic() + plan.timeout
        tickets = None if prefix is None else {job.name: prefix for job in plan.jobs}
        self._stream = service.dispatcher.submit_many(plan.jobs, prefixes=tickets)

    def response(self):
        check(not self.plan.streaming, "expected a nonstreaming request")
        return self._responses.collect(self._stream, deadline=self._deadline)

    def chunks(self, *, heartbeat=None):
        check(self.plan.streaming, "expected a streaming request")
        return self._responses.chunks(self._stream, heartbeat=heartbeat, deadline=self._deadline)

    def close(self):
        self._stream.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
