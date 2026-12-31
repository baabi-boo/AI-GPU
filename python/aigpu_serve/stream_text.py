# SPDX-License-Identifier: Apache-2.0
"""Incremental Unicode stop matches and token provenance for streaming APIs."""

from __future__ import annotations

from bisect import bisect_right
from collections import deque
from dataclasses import dataclass

from .decoding import Patterns, StreamStop
from .errors import ResourceLimit, boolean, check, integer, state
from .sampling import Choice
from .tokenizer import Tokenizer, text


def stop_strings(value):
    if value is None:
        return ()
    if isinstance(value, str):
        value = (value,)
    check(isinstance(value, (list, tuple)) and 1 <= len(value) <= 16,
          "stop must be a string or up to 16 strings")
    words = (text(word, "stop", maximum=512) for word in value)
    return tuple(dict.fromkeys(words))


@dataclass(frozen=True, slots=True)
class TokenScore:
    """Offset is measured in visible Unicode code points, bytes in original token bytes."""
    choice: Choice
    offset: int
    token: str
    payload: bytes | None

    @classmethod
    def make(cls, codec, choice, offset):
        return cls(choice, offset, codec.token_text(choice.token), codec.token_bytes(choice.token))

    def as_chat(self, codec):
        def record(token, logprob, raw):
            return {"token": token, "logprob": logprob,
                    "bytes": list(raw) if raw is not None else None}

        values = []
        for alternative in self.choice.alternatives:
            token = alternative.token
            values.append(record(codec.token_text(token), alternative.logprob, codec.token_bytes(token)))
        return {**record(self.token, self.choice.logprob, self.payload), "top_logprobs": values}

    def alternatives(self, codec):
        values = {}
        for item in self.choice.alternatives:
            label = codec.token_text(item.token)
            # Multiple single-byte tokens can display the replacement
            # character. The legacy string-keyed response has only one slot.
            if label not in values or item.logprob > values[label]:
                values[label] = item.logprob
        return values


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str
    scores: tuple[TokenScore, ...]
    stop: str | None

    def legacy_scores(self, codec, *, base=0):
        return {"tokens": [item.token for item in self.scores],
                "token_logprobs": [item.choice.logprob for item in self.scores],
                "text_offset": [item.offset + base for item in self.scores],
                "top_logprobs": [item.alternatives(codec) for item in self.scores]}

    def chat_scores(self, codec):
        return {"content": [item.as_chat(codec) for item in self.scores]}


@dataclass(frozen=True, slots=True)
class _Segment:
    offset: int
    value: str
    choices: tuple[tuple[Choice, int], ...]

    @property
    def end(self):
        return self.offset + len(self.value)


def _boundaries(raw, value):
    """Byte index of each Unicode scalar under UTF-8 replacement decoding."""
    start = 0
    yield start
    for ch in value:
        if ch == "\ufffd" and not raw.startswith(b"\xef\xbf\xbd", start):
            # An invalid prefix of up to three bytes can become visible
            # only once the next (independent) token is decoded.
            try:
                raw[start:start + 4].decode()
            except UnicodeDecodeError as exc:
                start += exc.end
            else:
                state(False, "missing invalid UTF-8 sequence")
        else:
            start += len(ch.encode())
        yield start


def _segments(codec, offset, value, choices):
    """Split where both tokens and decoded code points have a boundary."""
    if len(choices) <= 1 or len(value) == 1:
        yield _Segment(offset, value, tuple((choice, offset) for choice in choices))
        return
    pieces = [codec.token_bytes(item.token) for item in choices]
    if all(pieces):
        raw = b"".join(pieces)
        if raw.decode(errors="replace") == value:
            edges = list(_boundaries(raw, value))
            first = cursor = 0
            group = []
            for item, piece in zip(choices, pieces):
                start = bisect_right(edges, cursor) - 1
                group.append((item, offset + start))
                cursor += len(piece)
                end = bisect_right(edges, cursor) - 1
                if edges[end] == cursor:
                    yield _Segment(offset + first, value[first:end], tuple(group))
                    group.clear()
                    first = end
            state(first == len(value), "invalid UTF-8 segmentation")
            return
    # Contextual decoders may normalize whitespace or fuse pieces.
    yield _Segment(offset, value, tuple((choice, offset) for choice in choices))


class TextStream:
    """Convert visible sampled choices to text without releasing a possible stop.

    Matching runs on decoded Unicode, independent of the tokenizer's greedy
    segmentation. A complete stop retires the stream, even within a token.
    A partially visible token then has no score record because its original
    bytes would reveal the hidden stop text.
    """

    def __init__(self, codec, *, stops=None, max_tokens=4096, max_bytes=1 << 24,
                 logprobs=False, max_scores=1 << 20):
        check(isinstance(codec, Tokenizer), "expected a tokenizer")
        self.codec = codec
        self.decoder = codec.decoder(max_tokens=max_tokens, max_bytes=max_bytes)
        self.logprobs = boolean(logprobs, "logprobs")
        self.max_scores = integer(max_scores, "score limit", 1)
        self.scored = 0
        strings = stop_strings(stops)
        patterns = Patterns([tuple(map(ord, s)) for s in strings], 0x110000)
        self._matcher = StreamStop(patterns)
        self._checking = bool(patterns)
        self._segments = deque()
        self._pending = []
        self._seen = self._safe = self._sent = 0
        self._closed = False
        self.stop = None

    @property
    def closed(self):
        return self._closed

    @property
    def characters(self):
        return self._sent

    def _add(self, part):
        if not part:
            return
        split = len(self._pending) - self.decoder.pending_tokens if self.logprobs else 0
        state(split >= 0, "invalid pending byte count")
        self._segments.extend(_segments(self.codec, self._seen, part, self._pending[:split]))
        del self._pending[:split]
        self._seen += len(part)
        if not self._checking:
            self._safe = self._seen
            return
        for ch in part:
            self._safe += len(self._matcher.push(ord(ch)))
            if self._matcher.match:
                self.stop = "".join(map(chr, self._matcher.match))
                self._closed = True
                return

    def _drain(self):
        parts = []
        records = []
        while self._segments:
            fragment = self._segments[0]
            if fragment.end > self._safe:
                if self._closed:
                    length = max(0, self._safe - fragment.offset)
                    parts.append(fragment.value[:length])
                    self._sent += length
                    self._segments.clear()
                break
            self._segments.popleft()
            state(fragment.offset == self._sent, "inconsistent decoded text offset")
            parts.append(fragment.value)
            self._sent = fragment.end
            if self.logprobs:
                for choice, offset in fragment.choices:
                    records.append(TokenScore.make(self.codec, choice, offset))
        if self._closed:
            state(self._safe == self._sent, "unpublished decoded content")
            self._pending.clear()
        return TextDelta("".join(parts), tuple(records), self.stop)

    def push(self, choices, *, final=False):
        state(not self.closed, "text stream already closed")
        boolean(final, "final")
        for choice in choices:
            check(isinstance(choice, Choice), "expected selected token")
            part = self.decoder.push(choice.token)
            if self.logprobs and choice.token not in self.codec.control:
                self.scored += len(choice.alternatives) + 1
                check(self.scored <= self.max_scores, "output score budget exceeded", ResourceLimit)
                self._pending.append(choice)
            self._add(part)
            if self.closed:
                break
        if final and not self.closed:
            self._add(self.decoder.finish())
            if not self.closed:
                if self._checking:
                    self._safe += len(self._matcher.finish())
                self._closed = True
            self._pending.clear()
        return self._drain()

    def finish(self):
        return self.push((), final=True)
