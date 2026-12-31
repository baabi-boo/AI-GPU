# Acoustic models with native recurrent stages

The W19 software path in `aigpu_torch.speech.models` composes a precomputed
feature batch or a native waveform frontend with an acoustic encoder, a
CTC classifier and an optional recurrent transducer. All bound layers use a
single live kernel session. A host session runs the C++ reference backend.
Pass a matching module to the session for the RV64 path. Selecting the
`aigpu` tensor device controls PyTorch storage independently of that choice.
Ragged metadata, masking, casting, tokenization and orchestration remain
PyTorch and Python operations. Examples assume the configured PyTorch
environment with the training library in `AIGPU_TORCH_LIBRARY`.

## Sharing the encoder

`Stage` controls input frame context, stride, recurrence, output projection
and skip connections. Setting `residual=True` adds the original features to
the recurrent output and requires the same frame rate and width. Per-layer
dropout masks can be replayed in training. Stages with bidirectional cells,
context or subsampling need the complete sequence. For plain forward stages
pass the returned state tuple into a later encoder call. This continuation
starts after feature extraction. Independent Fourier transforms of two
adjacent chunks need their own boundary handling.

`FeatureBatch` carries the post-splice lengths and time grid. Target windows
are in encoder frames, so supply windows after all time reductions. Sharing
a transcript between the two losses does not guarantee a feasible CTC
alignment. Adjacent repeated labels require an intervening CTC blank.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech.models import Classifier, Encoder, Recognizer, Stage, TransducerHead
from aigpu_torch.speech.text import Vocabulary

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    model = Recognizer(
        Encoder(session, 4, [Stage(6), Stage(6, residual=True)]),
        Vocabulary(["", "a", "b"]),
        classifier=Classifier(session, 6, 3),
        transducer=TransducerHead(session, 6, 3, 4, Stage(5), 7),
        ctc_weight=0.3,
    )
    frames = torch.randn(2, 8, 4, requires_grad=True)
    results = model(frames, ["aba", "aa"], torch.tensor([8, 5]), posterior=True)
    results.loss.backward()
    assert torch.isfinite(frames.grad).all() and not frames.grad[1, 5:].any()
    assert not results.ctc.posterior.requires_grad
    assert not results.transducer.blank.requires_grad
```

A predictor runs on the start symbol and every valid nonblank label.
The start symbol defaults to the blank embedding. An extra learned start
row at index `classes` is also supported. Only nonblank emissions advance
the prediction state. The joint objective uses the fused kernel for the
complete lattice. `TransducerHead.log_probs` scores corresponding projected
rows during search. Training-time delay penalties are external to those
acoustic probabilities.

## Alignment and text

The classifier passes the configured logit scale and cap to its default
decoder. Select `classifier.decoder("prefix", beam=8, paths=3)` for
alternatives or supply references for forced alignment. Each aligned
word contains a half-open encoder frame span. The time grid represents
feature windows, not the effective receptive field of recurrent layers.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.audio import Fourier, STFT
from aigpu_torch.audio.mel import FilterBank, Mel
from aigpu_torch.audio.frontend import Frontend
from aigpu_torch.speech.models import Classifier, Encoder, Recognizer, Stage
from aigpu_torch.speech.text import Vocabulary

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    frontend = Frontend(Fourier(session, STFT(16, 4)),
                        FilterBank(session, Mel(16, 4, scale="linear")))
    model = Recognizer(Encoder(session, 4, [Stage(4)]), Vocabulary(["", "a", "b"]),
                       frontend=frontend, classifier=Classifier(session, 4, 3)).eval()
    audio = torch.randn(1, 40)
    aligned = model.transcribe(audio, targets=["ab"])[0][0]
    assert aligned.text == "ab"
    assert aligned.intervals(frontend.clock, length=40)[0][0] == "ab"
```

Run `test_recognizer` with the existing kernel fixtures. The separate
`recognizer_roundtrip.py` drives one GRU, projection and CTC forward and
backward on both native paths. Its comparator uses `torch.nn.GRU`,
`torch.nn.Linear` and `torch.nn.functional.ctc_loss` with the same weights.
These small untrained examples check execution and derivatives. They do
not measure speech accuracy or hardware throughput.
