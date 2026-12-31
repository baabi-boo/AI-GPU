# SPDX-License-Identifier: Apache-2.0
"""Check prefix merging, timestamps and nonacoustic scores against enumerated paths."""

from collections import defaultdict
import itertools
import json
import math
import os

import torch

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech.decode import Decoder


def runs(path, blank):
    result = []
    start = 0
    for label, group in itertools.groupby(path):
        stop = start + len(list(group))
        if label != blank:
            result.append((label, start, stop))
        start = stop
    return tuple(result)


def exhaustive(x, blank, transition, bonus):
    frames, classes = x.shape
    transcripts = defaultdict(list)
    for path in itertools.product(range(classes), repeat=frames):
        spans = runs(path, blank)
        labels = tuple(k for k, a, b in spans)
        logp = math.fsum(float(x[i, c]) for i, c in enumerate(path))
        transcripts[labels].append((logp, spans, path))
    result = []
    for labels, paths in transcripts.items():
        likelihood = math.log(math.fsum(math.exp(logp) for logp, _, _ in paths))
        rank = likelihood + len(labels) * bonus
        if transition is not None:
            for a, b in zip((blank, *labels), labels):
                rank += float(transition[a, b])
        result.append((rank, labels, likelihood, max(paths)))
    return sorted(result, reverse=True)


def compare(result, x, blank, transition, bonus):
    assert result.labels.dtype == torch.int64 and not result.rank_scores.requires_grad
    result = result.to("cpu")
    worst = 0.
    for batch, observed in enumerate(result.hypotheses()):
        expected = exhaustive(x[batch], blank, transition, bonus)
        assert len(observed) == min(len(expected), result.capacity)
        for index, item in enumerate(observed):
            score, tokens, likelihood, (viterbi, spans, path) = expected[index]
            assert item.tokens == tokens
            assert tuple((s.label, s.start, s.stop) for s in item.spans) == spans
            assert result.alignment[batch, index].tolist() == list(path)
            for a, b in ((score, item.score), (likelihood, item.likelihood), (viterbi, item.viterbi),
                         (math.exp(viterbi - likelihood), item.path_probability)):
                worst = max(worst, abs(a - b))
                assert math.isclose(a, b, abs_tol=3.e-6, rel_tol=5.e-6), (a, b)
    return worst


def run(session):
    torch.manual_seed(552)
    transition = torch.randn(3, 3) * .3
    bias = torch.randn(3) * .2
    x = torch.randn(1, 4, 3)
    spec = Decoder.prefix(16, 3, blank=1, bonus=.2, scale=.75, cap=2., timestamps=True)
    p = (((x.double() * spec.scale + bias) / spec.cap).tanh() * spec.cap).log_softmax(-1)
    opts = dict(transition=transition.to("aigpu:1"), bias=bias.to("aigpu:1"))
    source = x.to("aigpu:1").requires_grad_()
    observed = spec(session, source, **opts)
    assert str(observed.labels.device) == "aigpu:1"
    assert session.stats()["completed"] == 1
    assert session.calls()[0].footprint == spec.estimate(session, source, **opts)
    return dict(error=compare(observed, p, spec.blank, transition, spec.bonus),
                best=observed.best()[0].tokens, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
