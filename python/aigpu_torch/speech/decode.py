# SPDX-License-Identifier: Apache-2.0
"""CTC search, transcript ranking and frame-aligned acoustic likelihoods."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, fields
import math

import torch

from ..kernels.execution import (F32, Floats, Indices, Job, Port, Schedule, U32, U64,
                                 active, check, integer, pointers, require, scalar, select)
from ..kernels.session import Footprint
from ..nn.base import boolean
from .loss import KINDS, _ceil, _features, _parameters
from .transcript import IndexPort, Transcript, frame_lengths


_METHODS = ("greedy", "prefix", "forced")
_INDEX_RESULTS = frozenset(("counts", "lengths", "labels", "alignment", "starts", "stops"))


class _Shape(ct.Structure):
    _fields_ = [(k, U32) for k in (
        "batches", "tokens", "classes", "targets", "blank", "kind", "method",
        "flags", "beam", "paths", "top", "stride",
    )] + [(k, F32) for k in ("scale", "cap", "bonus", "threshold")]


class _Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in (
        "score_elements", "target_elements", "row_elements", "path_elements", "trie_nodes",
        "states", "checkpoint_rows", "search_bytes", "candidate_bytes", "traceback_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [
        ("scores", Floats), ("input_lengths", Indices), ("bias", Floats), ("transition", Floats),
        ("targets", Indices), ("target_lengths", Indices), ("first", Indices), ("stop", Indices),
        ("counts", Indices), ("lengths", Indices), ("labels", Indices), ("rank_scores", Floats),
        ("alignment", Indices), ("frame_scores", Floats), ("starts", Indices), ("stops", Indices),
        ("viterbi", Floats), ("likelihood", Floats),
    ]


def traceback_stride(tokens):
    """Minimize two checkpoint words per state plus one decision per replayed frame."""
    time = integer(tokens, "frames")
    root = max(1, math.isqrt(time // 2))
    # Among integer checkpoint counts, rounding time / count upward
    # preserves the minimum at a neighbor of the continuous minimizer.
    candidates = (root, root + 1)
    words = min(_ceil(time, n) + 2 * n for n in candidates)
    # Largest feasible number of checkpoints gives the shortest replay
    # on a tie. The upper root of n*(words-2*n) = time sets the bound.
    upper = (words + math.isqrt(words * words - 8 * time)) // 4
    return _ceil(time, upper)


@dataclass(frozen=True, slots=True)
class Span:
    label: int
    start: int
    stop: int
    log_score: float

    @property
    def duration(self):
        return self.stop - self.start

    @property
    def confidence(self):
        """Geometric mean of acoustic probabilities along this run."""
        return math.exp(self.log_score / self.duration)


@dataclass(frozen=True, slots=True)
class Hypothesis:
    tokens: tuple[int, ...]
    score: float
    spans: tuple[Span, ...] | None = None
    viterbi: float | None = None
    likelihood: float | None = None

    @property
    def path_probability(self):
        """Conditional mass of the reported Viterbi alignment given its transcript."""
        if self.likelihood is None or self.viterbi is None:
            return None
        return math.exp(min(0., self.viterbi - self.likelihood))


@dataclass(frozen=True, slots=True, eq=False)
class SearchResult:
    """Dense search results. An absent hypothesis has no rank in the corresponding row."""

    counts: torch.Tensor
    lengths: torch.Tensor
    labels: torch.Tensor
    rank_scores: torch.Tensor
    alignment: torch.Tensor | None = None
    frame_scores: torch.Tensor | None = None
    starts: torch.Tensor | None = None
    stops: torch.Tensor | None = None
    viterbi: torch.Tensor | None = None
    likelihood: torch.Tensor | None = None

    @property
    def batch(self):
        return self.counts.shape[0]

    @property
    def capacity(self):
        return self.labels.shape[1]

    @property
    def timestamps(self):
        return self.alignment is not None

    def to(self, device):
        def move(x):
            return None if x is None else x.to(device)
        return SearchResult(*(move(getattr(self, f.name)) for f in fields(self)))

    def mask(self):
        """True for returned alternatives, including genuine empty transcripts."""
        ranks = torch.arange(self.capacity, device=self.counts.device)
        return ranks[None, :] < self.counts[:, None]

    def transcript(self, rank=0, *, timed=False):
        """Repackage a complete rank as a training target, optionally with exact run windows."""
        integer(rank, "rank", low=0, high=self.capacity - 1)
        boolean(timed, "timed")
        check(not timed or self.timestamps, "timestamps were not requested")
        check(bool((self.counts.cpu() > rank).all()), "at least one sequence lacks this rank")
        width = self.lengths[:, rank].cpu().max().item()
        return Transcript.padded(self.labels[:, rank, :width], self.lengths[:, rank],
                                 first=self.starts[:, rank, :width] if timed else None,
                                 stop=self.stops[:, rank, :width] if timed else None)

    def _one(self, row, rank):
        n = int(self.lengths[row, rank])
        tokens = tuple(self.labels[row, rank, :n].tolist())
        score = float(self.rank_scores[row, rank])
        if not self.timestamps:
            return Hypothesis(tokens, score)
        ranges = []
        for pos, label in enumerate(tokens):
            a = int(self.starts[row, rank, pos])
            b = int(self.stops[row, rank, pos])
            require(0 <= a < b <= self.labels.shape[2], "invalid native run bounds")
            prob = math.fsum(self.frame_scores[row, rank, a:b].tolist())
            ranges.append(Span(label, a, b, prob))
        return Hypothesis(tokens, score, tuple(ranges),
                          float(self.viterbi[row, rank]), float(self.likelihood[row, rank]))

    def hypotheses(self):
        """Materialize tuples of ranked hypotheses and per-run statistics on the host."""
        host = self.to("cpu")
        return tuple(tuple(host._one(i, k) for k in range(n)) for i, n in enumerate(host.counts.tolist()))

    def best(self):
        """Use None for a missing forced path, distinct from an empty transcript."""
        host = self.to("cpu")
        return tuple(host._one(i, 0) if n else None for i, n in enumerate(host.counts.tolist()))


@dataclass(frozen=True, slots=True)
class Decoder:
    """Run greedy collapse, prefix beam search or transcript-constrained alignment."""

    method: str = "greedy"
    blank: int = 0
    kind: str = "logits"
    scale: float = 1.
    cap: float = 0.
    beam: int = 0
    paths: int = 1
    top: int = 0
    bonus: float = 0.
    threshold: float = 0.
    timestamps: bool = False
    allow_missing: bool = False
    stride: int | None = None

    def __post_init__(self):
        select(self.method, _METHODS, "decoder method")
        select(self.kind, KINDS[:2], "acoustic score convention")
        _parameters(self)
        boolean(self.timestamps, "timestamps")
        boolean(self.allow_missing, "allow_missing")
        integer(self.beam, "beam width", low=0, high=65535)
        integer(self.paths, "path count", high=65535)
        integer(self.top, "extension class count", low=0)
        object.__setattr__(self, "bonus", scalar(self.bonus, "insertion score"))
        object.__setattr__(self, "threshold", scalar(self.threshold, "pruning threshold", low=0.))
        if self.stride is not None:
            check(self.timestamps, "traceback stride requires timestamps")
            integer(self.stride, "traceback stride")
        if self.method == "prefix":
            check(self.paths <= self.beam, "path count exceeds beam width")
        else:
            check(self.paths == 1 and not (self.beam or self.top or self.bonus or self.threshold),
                  "beam options require prefix decoding")
        check(self.method == "forced" or not self.allow_missing, "only forced alignment allows missing paths")
        check(self.method != "forced" or self.timestamps, "forced alignment requires timestamps")

    @classmethod
    def forced(cls, **options):
        return cls(method="forced", timestamps=True, **options)

    @classmethod
    def prefix(cls, beam, paths=1, **options):
        return cls(method="prefix", beam=beam, paths=paths, **options)

    def _bind(self, scores, input_lengths, bias, transition, targets):
        b, t, c = _features(scores, self.blank)
        check(self.stride is None or self.stride <= t, "traceback stride exceeds available frames")
        check(self.top < c, "top cannot exceed nonblank class count")
        check(transition is None or self.method == "prefix", "transition scores require prefix search")
        check(bias is None or self.kind == "logits", "class bias requires logits")
        arguments = active(dict(scores=scores, input_lengths=frame_lengths(scores, input_lengths),
                                bias=bias, transition=transition))
        width = 0
        if self.method == "forced":
            check(isinstance(targets, Transcript) and targets.batch == b, "supply one reference per sequence")
            width = targets.capacity
            arguments.update(targets.to(scores.device).arguments())
        else:
            check(targets is None, "references require forced alignment")
        return _Search(self, b, t, c, width, frozenset(arguments)), arguments

    @torch.no_grad()
    def estimate(self, session, scores, input_lengths=None, *, bias=None, transition=None, targets=None):
        job, values = self._bind(scores, input_lengths, bias, transition, targets)
        return job.requested(session, values, ())

    @torch.no_grad()
    def __call__(self, session, scores, input_lengths=None, *, bias=None, transition=None, targets=None):
        job, values = self._bind(scores, input_lengths, bias, transition, targets)
        result = job.apply(session, values)
        return SearchResult(**dict(zip(job.outputs, result.values, strict=True)))


@dataclass(frozen=True, slots=True)
class _Search(Job):
    spec: Decoder
    batch: int
    time: int
    classes: int
    targets: int
    supplied: frozenset[str]

    name = "aigpu_decode"

    @property
    def inputs(self):
        c, b, s = self.classes, self.batch, self.targets
        entries = dict(scores=Port((b, self.time, c)), input_lengths=IndexPort((b,)), bias=Port((c,)),
                       transition=Port((c, c)), target_lengths=IndexPort((b,)))
        if s:
            for key in ("targets", "first", "stop"):
                entries[key] = IndexPort((b, s))
        return {k: v for k, v in entries.items() if k in self.supplied}

    @property
    def outputs(self):
        rows = self.batch, self.spec.paths
        shape = (*rows, self.time)
        entries = dict(counts=IndexPort((self.batch,)), lengths=IndexPort(rows),
                       labels=IndexPort(shape), rank_scores=Port(rows, differentiable=False))
        if self.spec.timestamps:
            entries.update(alignment=IndexPort(shape), frame_scores=Port(shape, differentiable=False),
                           starts=IndexPort(shape), stops=IndexPort(shape),
                           viterbi=Port(rows, differentiable=False), likelihood=Port(rows, differentiable=False))
        return entries

    def result_type(self, key, source):
        return torch.int64 if key in _INDEX_RESULTS else torch.float32

    def _shape(self):
        s = self.spec
        flags = (int("bias" in self.supplied) | (int("transition" in self.supplied) << 1)
                 | (int("first" in self.supplied) << 2) | (int(s.timestamps) << 3)
                 | (int(s.allow_missing) << 4))
        stride = (s.stride or traceback_stride(self.time)) if s.timestamps else 0
        return _Shape(self.batch, self.time, self.classes, self.targets, s.blank, KINDS.index(s.kind),
                      _METHODS.index(s.method), flags, s.beam, s.paths, s.top, stride,
                      s.scale, s.cap, s.bonus, s.threshold)

    def prepare(self, context, gradients):
        require(not gradients, "search is nondifferentiable")
        require(ct.sizeof(_Shape) == 64 and _Shape.scale.offset == 48 and ct.sizeof(_Sizes) == 104
                and ct.sizeof(_Arrays) == 18 * ct.sizeof(ct.c_void_p), "decoder C ABI mismatch")
        protocol = context.protocol(self.name, _Shape, _Sizes, _Arrays)
        shape = self._shape()
        sizes = protocol.requirements(shape)
        n, t = self.batch * self.spec.paths, self.time
        require((sizes.score_elements, sizes.target_elements, sizes.row_elements, sizes.path_elements)
                == (self.inputs["scores"].elements, self.batch * self.targets, n, n * t),
                "inconsistent decoder extent")
        states = min(t, self.targets) if self.spec.method == "forced" else t
        states = 2 * states + 1 if shape.stride else 0
        nodes = 1 + t * shape.beam if shape.beam else 0
        rows = _ceil(t, shape.stride) if shape.stride else 0
        require((sizes.states, sizes.trie_nodes, sizes.checkpoint_rows) == (states, nodes, rows),
                "unexpected decoder state geometry")
        require(sizes.workspace_bytes == sizes.search_bytes + sizes.candidate_bytes + sizes.traceback_bytes,
                "inconsistent decoder workspace")
        read, write = self.volumes(())
        require(sizes.staging_bytes == write and sizes.device_bytes == read + write + sizes.workspace_bytes,
                "inconsistent decoder staging requirements")
        native = context.native is not None
        footprint = Footprint(read, write, write if native else write + sizes.workspace_bytes,
                              sizes.device_bytes if native else 0)
        return Schedule(footprint, shape, protocol)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        pointers(arrays, **data.inputs, **data.outputs)
        plan.protocol.run(plan.config, arrays)
