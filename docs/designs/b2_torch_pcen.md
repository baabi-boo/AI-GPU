# Per-channel energy normalization on B2

`aigpu_torch.audio.pcen.PCEN` takes nonnegative energy frames in batch,
time, channel order. An optional reference on the same grid drives the
smoother. A positive radius takes the largest value in a clipped channel
neighborhood. The lower channel wins ties and receives the corresponding
derivative. The five floating controls can independently be scalars or
channel vectors. Values are checked in the [native API](../../sw/libs/aigpu_dnn/pcen/native.h).

A sequence starts at its supplied initial state or zero. With `prime=True`
the first observation instead sets the level directly. A reset repeats
that rule at the marked frame. Empty sequences preserve their incoming
state and padded outputs are zero. Backward accepts independent cotangents
for the compressed signal and final state. A requested trace is detached.
Only the reported derivatives are replayed, with checkpoint stride chosen
to minimize combined checkpoint and replay storage by default.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.audio.pcen import PCEN

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.rand(2, 9, 4, requires_grad=True)
    args = dict(smoothing=torch.tensor(.1), strength=torch.tensor(.75),
                exponent=torch.tensor(.5), bias=torch.tensor(2.),
                epsilon=torch.tensor(1.e-6), lengths=torch.tensor([9, 5]))
    kernel = PCEN(radius=1, prime=True)
    plan = kernel.estimate(session, x, **args)
    y = kernel(session, x, trace=True, **args)
    (y.result.mean() + y.final_state.mean()).backward()
    assert plan == session.calls()[-1].footprint
    assert not x.grad[1, 5:].any() and not y.trace.requires_grad
```

## Temporal partitioning

`aigpu_torch.audio.energy.Segments` introduces FP32 state boundaries
between native calls. The full kernel uses a wider accumulator within a
segment. Small rounding differences can therefore arise when partitioning.
The policy splits at active reset frames and at the maximum width. Rows
with a fresh priming event are separated from continuing rows. A mixed
segment needs at most two kernel calls. The segment limit bounds the
number of time intervals. The session budget applies to a single call
and excludes the retained PyTorch graph, concatenation and index buffers.
With `truncate=True` the carry entering a later segment is detached.
An explicit initial state still receives derivatives from each fresh reset.

`EnergyNorm` supports both fixed and trainable controls. It maps learned
unit-interval values with sigmoid and positive offsets with softplus.
Initialize trainable controls to normal FP32 values strictly inside their domain. Use
`rate_from_time_constant` for the coefficient of a sampled exponential.

```python
import os
import torch
from aigpu_torch.audio.energy import EnergyNorm, Segments, rate_from_time_constant
from aigpu_torch.audio.features import FeatureBatch
from aigpu_torch.audio.pcen import PCEN
from aigpu_torch.kernels import Session

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = EnergyNorm(session, 5, spec=PCEN(prime=True), segments=Segments(4),
                       trainable=("strength", "smoothing"), shared=("epsilon",),
                       smoothing=rate_from_time_constant(.4, 16000, 160))
    features = FeatureBatch(torch.rand(3, 11, 5), torch.tensor([11, 5, 0]))
    reset = torch.zeros(3, 11, dtype=torch.bool)
    reset[1, 3] = True
    output, state = layer.features(features, reset=reset)
    output.data.square().mean().backward()
    assert torch.isfinite(layer.raw_strength.grad).all() and not state[2].any()
```

Use the PyTorch integration environment from the software handoff.
`test_pcen` includes the tiny-bias exponent derivative, maximum ties,
reset partitions and terminal-only losses. `pcen_roundtrip.py` compares
all eight floating inputs against a double-precision PyTorch tape on
both the C++ host path and RV64 SimX. These are software exercises.
