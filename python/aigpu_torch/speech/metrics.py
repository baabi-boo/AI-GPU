# SPDX-License-Identifier: Apache-2.0
"""Word, character and token error scoring with reproducible edit paths."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import zip_longest
import math

from ..kernels.execution import check, integer, select
from .decode import Hypothesis, SearchResult
from .text import Normalization, Utterance, Vocabulary


@dataclass(frozen=True, slots=True)
class Counts:
    matches: int = 0
    substitutions: int = 0
    deletions: int = 0
    insertions: int = 0

    def __post_init__(self):
        for field in self.values:
            integer(field, "edit count", low=0, high=(1 << 63) - 1)

    @property
    def values(self):
        return self.matches, self.substitutions, self.deletions, self.insertions

    def __add__(self, other):
        if not isinstance(other, Counts):
            return NotImplemented
        return Counts(*(a + b for a, b in zip(self.values, other.values, strict=True)))

    @property
    def reference(self):
        return self.matches + self.substitutions + self.deletions

    @property
    def hypothesis(self):
        return self.matches + self.substitutions + self.insertions

    @property
    def distance(self):
        return self.substitutions + self.deletions + self.insertions

    @property
    def rate(self):
        """An empty reference has zero rate for silence and one error per insertion."""
        return self.distance / max(1, self.reference)

    @property
    def precision(self):
        if self.hypothesis:
            return self.matches / self.hypothesis
        return float(not self.reference)

    @property
    def recall(self):
        if self.reference:
            return self.matches / self.reference
        return float(not self.hypothesis)


@dataclass(frozen=True, slots=True)
class Edit:
    operation: str
    source: int
    destination: int


@dataclass(frozen=True, slots=True)
class Alignment:
    reference: tuple
    hypothesis: tuple
    edits: tuple[Edit, ...]
    counts: Counts

    def differences(self):
        """Yield operation, reference unit and result unit, with None on a gap."""
        for edit in self.edits:
            if edit.operation != "match":
                yield (edit.operation,
                       None if edit.operation == "insert" else self.reference[edit.source],
                       None if edit.operation == "delete" else self.hypothesis[edit.destination])

    def mapping(self):
        """Map each reference unit to its matching or substituted hypothesis index."""
        result = [None] * len(self.reference)
        for e in self.edits:
            if e.operation in ("match", "substitute"):
                result[e.source] = e.destination
        return tuple(result)


def _row(ref, hyp, a, b, i, j, reverse=False):
    """One Levenshtein frontier over subranges without copying token lists."""
    width = j - i
    prev = list(range(width + 1))
    row = [0] * (width + 1)
    for k in range(b - a):
        row[0] = k + 1
        item = ref[b - 1 - k if reverse else a + k]
        for col in range(width):
            candidate = hyp[j - 1 - col if reverse else i + col]
            row[col + 1] = min(prev[col + 1] + 1, row[col] + 1, prev[col] + int(item != candidate))
        prev, row = row, prev
    return prev


def _trace(ref, hyp, a, b, i, j):
    """Hirschberg recursion, using the earliest minimizing split in the hypothesis."""
    while a < b and i < j and ref[a] == hyp[i]:
        yield Edit("match", a, i)
        a += 1
        i += 1
    if a == b:
        for pos in range(i, j):
            yield Edit("insert", a, pos)
        return
    if i == j:
        for pos in range(a, b):
            yield Edit("delete", pos, i)
        return
    if b - a == 1:
        match = next((pos for pos in range(i, j) if hyp[pos] == ref[a]), None)
        chosen = match if match is not None else i
        for pos in range(i, chosen):
            yield Edit("insert", a, pos)
        yield Edit("match" if match is not None else "substitute", a, chosen)
        for pos in range(chosen + 1, j):
            yield Edit("insert", b, pos)
        return
    middle = a + (b - a) // 2
    left = _row(ref, hyp, a, middle, i, j)
    right = _row(ref, hyp, middle, b, i, j, True)
    cut = min(range(i, j + 1), key=lambda pos: left[pos - i] + right[j - pos])
    del left, right
    yield from _trace(ref, hyp, a, middle, i, cut)
    yield from _trace(ref, hyp, middle, b, cut, j)


def _alignment(ref, hyp):
    edits = tuple(_trace(ref, hyp, 0, len(ref), 0, len(hyp)))
    counts = dict(match=0, substitute=0, delete=0, insert=0)
    for e in edits:
        counts[e.operation] += 1
    return Alignment(ref, hyp, edits, Counts(counts["match"], counts["substitute"],
                                            counts["delete"], counts["insert"]))


@dataclass(frozen=True, slots=True)
class Summary:
    sequences: int = 0
    incorrect: int = 0
    missing: int = 0
    counts: Counts = Counts()

    @property
    def sequence_error_rate(self):
        return self.incorrect / max(1, self.sequences)

    def __add__(self, other):
        if not isinstance(other, Summary):
            return NotImplemented
        return Summary(self.sequences + other.sequences, self.incorrect + other.incorrect,
                       self.missing + other.missing, self.counts + other.counts)

    def add(self, result, *, missing=False):
        check(isinstance(result, Alignment), "expected an edit alignment")
        return self + Summary(1, int(missing or result.counts.distance != 0), int(missing), result.counts)


@dataclass(frozen=True, slots=True)
class Evaluation:
    top: Summary
    oracle: Summary
    ranks: tuple[int | None, ...]


@dataclass(frozen=True, slots=True)
class ErrorRate:
    """Bounded, additive corpus scoring with an optional N-best oracle."""

    unit: str = "word"
    normalize: Normalization = Normalization()
    max_cells: int = 1 << 24

    def __post_init__(self):
        select(self.unit, ("word", "character", "nonspace", "token"), "error unit")
        check(isinstance(self.normalize, Normalization), "expected a normalization policy")
        integer(self.max_cells, "alignment cell limit", high=(1 << 63) - 1)

    def units(self, value):
        if self.unit == "token":
            if isinstance(value, Utterance):
                value = value.hypothesis
            if isinstance(value, Hypothesis):
                return value.tokens
            check(type(value) in (list, tuple), "supply explicit label indices for token error")
            return tuple(integer(x, "token", low=0) for x in value)
        text = self.normalize(value.text if isinstance(value, Utterance) else value)
        if self.unit == "word":
            return tuple(text.split())
        if self.unit == "nonspace":
            text = text.replace(" ", "")
        return tuple(text)

    def _check(self, ref, hyp):
        check((len(ref) + 1) * (len(hyp) + 1) <= self.max_cells, "edit comparison exceeds cell limit")

    def align(self, reference, hypothesis):
        ref, hyp = self.units(reference), self.units(hypothesis)
        self._check(ref, hyp)
        return _alignment(ref, hyp)

    def distance(self, reference, hypothesis):
        ref, hyp = self.units(reference), self.units(hypothesis)
        self._check(ref, hyp)
        if len(ref) < len(hyp):
            ref, hyp = hyp, ref
        return _row(ref, hyp, 0, len(ref), 0, len(hyp))[-1]

    def corpus(self, references, hypotheses):
        """Aggregate raw error counts. A missing item contributes deletions and a sequence error."""
        sentinel = object()
        total = Summary()
        empty = () if self.unit == "token" else ""
        for ref, hyp in zip_longest(references, hypotheses, fillvalue=sentinel):
            check(ref is not sentinel and hyp is not sentinel, "corpus length mismatch")
            result = self.align(ref, empty if hyp is None else hyp)
            total = total.add(result, missing=hyp is None)
        return total

    def evaluate(self, references, result, *, vocabulary=None):
        """Score the first rank and lowest-error rank per utterance. Ties prefer earlier ranks."""
        check(isinstance(result, SearchResult), "expected a decoder result")
        check(type(references) in (list, tuple) and len(references) == result.batch,
              "one reference required per decoded row")
        if self.unit == "token":
            choices = result.hypotheses()
            empty = ()
        else:
            check(isinstance(vocabulary, Vocabulary), "word and character scoring require a vocabulary")
            choices = vocabulary.alternatives(result)
            empty = ""
        top = best = Summary()
        ranks = []
        for ref, items in zip(references, choices, strict=True):
            if not items:
                alignment = self.align(ref, empty)
                top = top.add(alignment, missing=True)
                best = best.add(alignment, missing=True)
                ranks.append(None)
                continue
            first = self.align(ref, items[0])
            top = top.add(first)
            rank = 0
            quality = first.counts.distance
            for k in range(1, len(items)):
                if quality == 0:
                    break
                errors = self.distance(ref, items[k])
                if errors < quality:
                    rank, quality = k, errors
            best = best.add(first if rank == 0 else self.align(ref, items[rank]))
            ranks.append(rank)
        return Evaluation(top, best, tuple(ranks))


@dataclass(frozen=True, slots=True)
class Timing:
    """Boundary errors for exactly matched word pairs, expressed in seconds."""

    matched: int
    starts: float
    stops: float
    overlap: float
    within: int
    tolerance: float

    @property
    def mean_start_error(self):
        return self.starts / self.matched if self.matched else None

    @property
    def mean_stop_error(self):
        return self.stops / self.matched if self.matched else None

    @property
    def mean_iou(self):
        return self.overlap / self.matched if self.matched else None

    @property
    def accuracy(self):
        return self.within / self.matched if self.matched else None

    def __add__(self, other):
        if not isinstance(other, Timing):
            return NotImplemented
        check(self.tolerance == other.tolerance, "different boundary tolerances")
        return Timing(self.matched + other.matched, self.starts + other.starts, self.stops + other.stops,
                      self.overlap + other.overlap, self.within + other.within, self.tolerance)


def timing(reference, hypothesis, *, tolerance=.05, max_cells=1 << 24):
    """Compare sequences of (word, start, stop) against the text alignment."""
    check(type(tolerance) in (float, int) and math.isfinite(tolerance) and tolerance >= 0.,
          "invalid timing tolerance")

    def validate(entries):
        check(type(entries) in (tuple, list), "expected timestamped word entries")
        for item in entries:
            check(type(item) in (tuple, list) and len(item) == 3, "expected (word, start, stop)")
            word, a, b = item
            check(type(word) is str and len(word.split()) == 1 and word.strip() == word, "invalid word")
            check(all(type(v) in (float, int) and math.isfinite(v) for v in (a, b)) and 0 <= a <= b,
                  "invalid timing range")
        return " ".join(x[0] for x in entries)

    edits = ErrorRate(max_cells=max_cells).align(validate(reference), validate(hypothesis)).edits
    count = within = 0
    start = stop = overlap = 0.
    for edit in edits:
        if edit.operation != "match":
            continue
        _, a, b = reference[edit.source]
        _, c, d = hypothesis[edit.destination]
        count += 1
        da, db = abs(a - c), abs(b - d)
        start += da
        stop += db
        within += int(max(da, db) <= tolerance)
        union = max(b, d) - min(a, c)
        overlap += max(0., min(b, d) - max(a, c)) / union if union else 1.
    return Timing(count, start, stop, overlap, within, float(tolerance))
