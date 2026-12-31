# Streaming transducer recognition

`aigpu_torch.speech.inference.Search` decodes projected joint scores
from the [recurrent transducer head](b2_torch_recognizer.md). It accepts
`FeatureBatch` chunks of encoder outputs. Each row advances by its own
valid frame count. A blank advances time without changing the predictor.
An emission advances the predictor without consuming a frame. Multiple
labels can therefore share a timestamp. The start embedding is consumed
once, before any acoustic evidence.

With `beam=0` the highest scoring class wins, breaking exact ties by
lower ID. A positive beam runs time-synchronous search. At each emission
depth it keeps the best nonblank extensions and adds the blank extension
of every surviving prefix to the next-frame candidates. Prefixes with
the same tokens merge by log-sum-exp at the frame boundary. The search
retains the highest scoring individual alignment for timestamps. At the
symbol limit the blank still contributes its actual log probability.
Scores reflect retained paths only, including the final blank on each
frame. They exclude training-only delay penalties.
Ranking and alignment probabilities retain the residual of accumulated
log scores. Displayed scores can round to the same float for distinct
paths with a very large common blank cost.

```python
import os
import torch
from aigpu_torch.audio.features import FeatureBatch
from aigpu_torch.kernels import Session
from aigpu_torch.speech.inference import Search
from aigpu_torch.speech.models import Stage, TransducerHead
from aigpu_torch.speech.text import FrameClock, Vocabulary

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    alphabet = Vocabulary(["", "a", "b"])
    head = TransducerHead(session, 3, 3, 2, Stage(2), 3).eval()
    clock = FrameClock(16000, 160)
    search = Search(beam=3, paths=2, symbols_per_frame=2)
    stream = search.start(head, batch=2)
    encoded = torch.randn(2, 4, 3)
    stream.push(FeatureBatch(encoded[:, :2], clock=clock))
    stream.push(FeatureBatch(encoded[:, 2:], torch.tensor([2, 1]), clock))
    assert stream.frames == (4, 3)
    text = [prediction.text(alphabet) for prediction in stream.best()]
    times = [prediction.intervals(alphabet, clock) for prediction in stream.best()]
    assert len(text) == len(times) == 2
```

Use one caller per stream, a fixed evaluation model and a live native
session. Start a new stream after changing weights. Standard in-place
parameter changes are checked using PyTorch version counters. The
caller supplies chunks in order and keeps the same row identities and
clock. A failed push does not install a partial frontier. Prior native
work is still reflected in session counters.

The per-push logit limit uses the worst-case number of joint rows
across all active frames. The prefix slot budget reserves both the
prior and tentative token lists, local expansion and merge keys.
Layer buffers and each kernel invocation have separate budgets.
The predictor, joint activations and projections use the native training
library. Ranking, path merging and timestamp bookkeeping run on the host.
Run `test_transducer_search` in the [PyTorch environment](b2_torch_kernels.md)
for exhaustive two-frame comparison, independent ragged chunking, projected
scores, repeated symbols, local fault injection and state validation.
This is host execution coverage using a small untrained network.
