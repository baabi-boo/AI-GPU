# SPDX-License-Identifier: Apache-2.0
"""Tokenize transcripts and turn aligned decoder paths into timed words."""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import MappingProxyType
import unicodedata

from ..kernels.execution import check, integer, select
from ..nn.base import boolean
from .decode import Hypothesis, SearchResult
from .transcript import Transcript


@dataclass(frozen=True, slots=True)
class FrameClock:
    """Frame interval geometry in original audio samples.

    Frame i begins at offset + hop * i. The final frame of a run
    contributes window samples. Intervals may overlap for windowed audio.
    """

    rate: int
    hop: int
    window: int | None = None
    offset: int = 0

    def __post_init__(self):
        integer(self.rate, "sample rate")
        integer(self.hop, "frame shift")
        if self.window is not None:
            integer(self.window, "window length")
        integer(self.offset, "sample offset", low=-(1 << 63), high=(1 << 63) - 1)

    def downsample(self, stride, *, kernel=1, dilation=1, left=0):
        """Compose a strided or dilated temporal layer with this clock."""
        integer(stride, "stride")
        integer(kernel, "kernel")
        integer(dilation, "dilation")
        integer(left, "left padding", low=0)
        width = (self.window or self.hop) + (kernel - 1) * self.hop * dilation
        return FrameClock(self.rate, stride * self.hop, width, self.offset - left * self.hop)

    def samples(self, first, stop, *, length=None):
        integer(first, "first frame", low=0)
        integer(stop, "frame limit", low=first + 1)
        start = max(0, self.offset + self.hop * first)
        end = max(0, self.offset + self.hop * (stop - 1) + (self.window or self.hop))
        if length is not None:
            integer(length, "recording length", low=0, high=(1 << 63) - 1)
            return min(start, length), min(end, length)
        return start, end

    def seconds(self, first, stop, *, length=None):
        a, b = self.samples(first, stop, length=length)
        return a / self.rate, b / self.rate


@dataclass(frozen=True, slots=True)
class Normalization:
    """Apply the same Unicode and whitespace policy on reference and decoded words."""

    form: str = "NFC"
    casefold: bool = False
    punctuation: str = "preserve"

    def __post_init__(self):
        select(self.form, ("NFC", "NFD", "NFKC", "NFKD", "none"), "Unicode normalization")
        select(self.punctuation, ("preserve", "drop", "space"), "punctuation policy")
        boolean(self.casefold, "casefold")

    def __call__(self, source):
        check(type(source) is str, "text must be a string")
        if self.form != "none":
            source = unicodedata.normalize(self.form, source)
        if self.casefold:
            source = source.casefold()
            if self.form != "none":
                source = unicodedata.normalize(self.form, source)
        if self.punctuation != "preserve":
            replacement = "" if self.punctuation == "drop" else " "
            source = "".join(replacement if unicodedata.category(c).startswith("P") else c for c in source)
        return " ".join(source.split())


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    first: int
    stop: int
    begin_frame: int | None = None
    end_frame: int | None = None
    confidence: float | None = None

    def interval(self, clock, *, length=None):
        check(isinstance(clock, FrameClock), "expected a FrameClock")
        check(self.begin_frame is not None and self.end_frame is not None, "word has no timestamps")
        return clock.seconds(self.begin_frame, self.end_frame, length=length)


@dataclass(frozen=True, slots=True)
class Utterance:
    hypothesis: Hypothesis
    words: tuple[Word, ...]

    @property
    def text(self):
        return " ".join(w.text for w in self.words)

    def intervals(self, clock, *, length=None):
        """Return text and half-open acoustic support for each word in seconds."""
        return tuple((w.text, *w.interval(clock, length=length)) for w in self.words)


class Vocabulary:
    """An ordered CTC alphabet with word separators or explicit word-start prefixes.

    Encoding minimizes the number of unknown characters, then the
    number of tokens. Equivalent segmentations prefer the longest
    first token. A separator label stands alone. With a word-start
    marker, each word is prefixed with the marker before tokenization.
    """

    __slots__ = ("_labels", "_by_name", "_trie", "_blank", "_unknown", "_separator",
                 "_prefix", "_normalize", "_max_text")

    def __init__(self, labels, *, blank=0, unknown=None, separator=None, prefix=None,
                 normalize=Normalization(), max_text=1 << 20):
        check(type(labels) in (list, tuple) and len(labels), "supply the ordered vocabulary")
        integer(blank, "blank", low=0, high=len(labels) - 1)
        integer(max_text, "maximum text length")
        check(isinstance(normalize, Normalization), "expected a normalization policy")
        check(all(type(x) is str and (x or k == blank) for k, x in enumerate(labels)),
              "only the blank may be spelled by an empty string")
        names = {s: k for k, s in enumerate(labels)}
        check(len(names) == len(labels), "all vocabulary entries must be distinct")
        if unknown is not None:
            integer(unknown, "unknown", low=0, high=len(labels) - 1)
            check(unknown != blank, "unknown token cannot equal blank")
        if separator is not None:
            check(type(separator) is str and separator and separator in names, "unknown separator")
            check(names[separator] not in (blank, unknown), "reserved separator")
        if prefix is not None:
            check(type(prefix) is str and len(prefix) == 1 and not prefix.isspace(),
                  "expected a non-space word-start character")
            check(separator is None, "choose either a word-start character or a separator label")
        self._labels = tuple(labels)
        self._by_name = MappingProxyType(names)
        self._blank = blank
        self._unknown = unknown
        self._separator = None if separator is None else names[separator]
        self._prefix = prefix
        self._normalize = normalize
        self._max_text = max_text
        trie = {}
        for idx, token in enumerate(labels):
            if idx in (blank, self._separator):
                continue
            check(all(not c.isspace() for c in token), "whitespace labels must be the separator")
            if prefix is not None:
                check(prefix not in token[1:] and (idx != unknown or not token.startswith(prefix)),
                      "a word-start character may appear only at a known token's start")
            if idx == unknown:
                continue
            node = trie
            for char in token:
                node = node.setdefault(char, {})
            node[None] = idx
        self._trie = trie

    @property
    def labels(self):
        return self._labels

    @property
    def blank(self):
        return self._blank

    def __len__(self):
        return len(self._labels)

    def index(self, token):
        return self._by_name[token]

    def _encode(self, word):
        if self._prefix is not None:
            check(self._prefix not in word, "source contains a reserved word-start marker")
            word = self._prefix + word
        n = len(word)
        costs = [None] * (n + 1)
        links = [None] * n
        costs[n] = (0, 0)
        for start in range(n - 1, -1, -1):
            node = self._trie
            if self._unknown is not None and word[start] != self._prefix:
                errors, count = costs[start + 1]
                costs[start] = errors + 1, count + 1
                links[start] = self._unknown, start + 1
            for j in range(start, n):
                node = node.get(word[j])
                if node is None:
                    break
                if None not in node or costs[j + 1] is None:
                    continue
                errors, count = costs[j + 1]
                candidate = errors, count + 1
                if costs[start] is None or candidate <= costs[start]:
                    costs[start] = candidate
                    links[start] = node[None], j + 1
        check(costs[0] is not None, "word cannot be represented in the vocabulary")
        pos = 0
        while pos < n:
            token, pos = links[pos]
            yield token

    def encode(self, text):
        check(type(text) is str and len(text) <= self._max_text, "input exceeds text budget")
        normalized = self._normalize(text)
        check(len(normalized) <= self._max_text, "normalized input exceeds text budget")
        words = normalized.split()
        check(len(words) <= 1 or self._prefix is not None or self._separator is not None,
              "multiple words require a separator or word-start marker")
        tokens = []
        for i, word in enumerate(words):
            if i and self._separator is not None:
                tokens.append(self._separator)
            tokens.extend(self._encode(word))
        return tuple(tokens)

    def transcripts(self, texts, *, device=None, max_slots=1 << 24):
        """Tokenize a batch, bounding the padded matrix before construction."""
        check(type(texts) in (list, tuple) and len(texts), "supply a sequence of texts")
        integer(max_slots, "transcript slot budget")
        check(len(texts) <= max_slots, "too many transcript rows")
        rows = []
        width = max_slots // len(texts)
        for text in texts:
            row = self.encode(text)
            check(len(row) <= width, "tokenized batch exceeds the slot budget")
            rows.append(row)
        return Transcript.rows(rows, device=device, max_slots=max_slots)

    def _words(self, tokens):
        start = 0
        parts = []
        for index, token in enumerate(tokens):
            integer(token, "token", low=0, high=len(self) - 1)
            check(token != self.blank, "collapse blanks before decoding")
            spelling = self._labels[token]
            boundary = token == self._separator
            leading = self._prefix is not None and spelling.startswith(self._prefix)
            if boundary or leading:
                if parts:
                    yield "".join(parts), start, index
                start = index + int(boundary)
                parts = []
            if not boundary:
                piece = spelling[1:] if leading else spelling
                if piece:
                    parts.append(piece)
        if parts:
            yield "".join(parts), start, len(tokens)

    def decode(self, tokens):
        check(type(tokens) in (list, tuple), "expected token indices")
        return " ".join(word for word, _, _ in self._words(tokens))

    def utterance(self, hypothesis):
        """Group contiguous token runs, excluding word separators and silence from confidence."""
        check(isinstance(hypothesis, Hypothesis), "expected a search hypothesis")
        spans = hypothesis.spans
        if spans is not None:
            check(tuple(s.label for s in spans) == hypothesis.tokens, "timestamps do not match the labels")
            end = 0
            for s in spans:
                check(end <= s.start < s.stop and math.isfinite(s.log_score) and s.log_score <= 0.,
                      "invalid acoustic span")
                end = s.stop
        words = []
        for word, a, b in self._words(hypothesis.tokens):
            if spans is None:
                words.append(Word(word, a, b))
            else:
                frames = sum(run.duration for run in spans[a:b])
                total = math.fsum(run.log_score for run in spans[a:b])
                words.append(Word(word, a, b, spans[a].start, spans[b - 1].stop, math.exp(total / frames)))
        return Utterance(hypothesis, tuple(words))

    def alternatives(self, result):
        check(isinstance(result, SearchResult), "expected decoder output")
        return tuple(tuple(self.utterance(h) for h in row) for row in result.hypotheses())
