# Transcript search, word timing and error measurement

[CTC search](b2_kernels.md#transcript-search-and-forced-alignment)
uses the same batch-major tensors and sessions as
[CTC training](b2_torch_ctc.md). The PyTorch search API runs under
`no_grad`, even when passed the training logits. Every call checks
the ABI counts, state geometry and memory demand before staging
tensors. Result indices are int64 tensors and scores use FP32.

## Search and realign

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech.decode import Decoder
from aigpu_torch.speech.metrics import ErrorRate
from aigpu_torch.speech.text import FrameClock, Vocabulary

vocab = Vocabulary(["", "a", "b", "|"], separator="|")
acoustic = torch.nn.functional.one_hot(torch.tensor([[1, 0, 3, 2, 2]]), len(vocab)).float() * 8
search = Decoder.prefix(beam=8, paths=3, timestamps=True)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    results = search(session, acoustic)
    words = vocab.alternatives(results)[0][0]
    assert words.text == "a b"
    intervals = words.intervals(FrameClock(rate=16000, hop=160))
    assert intervals == (("a", 0., .01), ("b", .03, .05))
    labels = results.transcript(timed=True)
    forced = Decoder.forced()(session, acoustic, targets=labels)
    torch.testing.assert_close(forced.viterbi, results.viterbi[:, :1])
    summary = ErrorRate().evaluate(["a b"], results, vocabulary=vocab)
    assert summary.top.counts.rate == 0 and summary.ranks == (0,)
```

The default `Decoder()` collapses the greedy path. Prefix search
ranks retained transcript masses with optional extension bonus and
bigram weights. Use `transition[blank, first]` for the first label
and `transition[previous, next]` for later extensions. The beam
can produce fewer hypotheses than requested. `top` limits nonblank
extensions at each step. A positive `threshold` limits log distance
from the leader.

With timestamps, each returned transcript receives an exact acoustic
alignment, independent of bonuses and beam pruning. The selected
stride minimizes two checkpoint words per state plus one traceback
decision per replayed frame. `Hypothesis.path_probability` estimates
the conditional probability of that one alignment. The calculation
subtracts two rounded FP32 log totals. Very large negative totals can
erase the difference and give an estimate of one even when several
paths carry comparable probability. `Word.confidence`
is the geometric mean of the selected nonblank frame probabilities,
excluding silence and explicit separator tokens. Neither quantity
estimates word correctness on unseen data.

`Decoder.forced` constrains the output to the given transcript.
`allow_missing=True` records zero alternatives on an impossible
match. `best()` then yields `None` for that row. A real empty
transcript is a returned hypothesis with zero tokens. `mask()`
distinguishes valid ranks from storage padding. `transcript` requires
the requested rank to exist on every row. Its timed form uses the
best-path spans as allowed token windows for a subsequent native
loss or alignment.

## Text and corpus accounting

```python
from aigpu_torch.speech.metrics import ErrorRate, timing
from aigpu_torch.speech.text import Normalization, Vocabulary

policy = Normalization(casefold=True, punctuation="space")
alphabet = Vocabulary(["", "▁sun", "set", "▁sea"], prefix="▁", normalize=policy)
assert alphabet.encode("Sunset, sea!") == (1, 2, 3)
targets = alphabet.transcripts(["Sun", "Sunset sea"])
assert targets.lengths.tolist() == [1, 3]
metric = ErrorRate(normalize=policy)
stats = metric.corpus(["sun", "Sunset sea!"], ["SUN", "sunset"])
assert stats.counts.deletions == 1 and stats.counts.rate == 1 / 3
edges = timing([("sun", 0., 1.)], [("sun", .1, 1.)], tolerance=.125)
assert edges.accuracy == 1 and edges.mean_iou == .9
```

Vocabulary encoding minimizes unknown characters, then token count
with longer first pieces breaking ties. A word-start marker must be
representable, even for a word with unknown initial characters.
A standalone marker token can provide that fallback. With an
explicit separator label, repeated separators decode as one boundary.
A vocabulary with neither convention encodes single words only.
The normalization policy applies when encoding text and independently
when scoring it. Decoding preserves the stored spelling.

`FrameClock` maps half-open frame spans to original samples and
seconds, with optional clipping to recording length. Use `downsample`
after a strided temporal layer to preserve its receptive field. Under
overlapping windows, adjacent words can have overlapping acoustic
support.

`ErrorRate` supports words, Unicode code points, nonspace code points
and token IDs. Edit distance uses unit costs. Recursive reconstruction
chooses the earliest minimizing hypothesis split after common prefixes.
A per-comparison cell limit bounds work. The corpus rate divides total
edits by total reference units, with a denominator of at least one.
Missing hypotheses count as sequence failures, including silence.
An N-best oracle takes the minimum edit distance per item and favors
earlier ranks on ties. Use `timing` for absolute boundary errors and
interval overlap on exactly matched words. Missing matches yield
`None` for the means.

The [test suite](../../tests/python/aigpu_torch/test_speech_decode.py)
checks exhaustive path masses, timing windows, budgets, Unicode and
edit accounting. Run [search_roundtrip.py](../../tests/python/aigpu_torch/search_roundtrip.py)
with the dispatch plugin and matching native images for the host
and bank-model RV64 simulator comparison.
