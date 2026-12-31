# Patch analysis, synthesis and pooling

These [vision operators](b2_torch_vision.md) use the native B2
`aigpu_patch` and `aigpu_pool` ABIs for host and RV64 execution. Use
one open session through backward, with the same library and kernel
image throughout. Modules support ordinary PyTorch state dictionaries
and `aigpu_torch.nn.bind`. FP32 kernel ports stage inputs and
derivatives separately from the caller's tensors.

## Patch layouts

`Patches.resolve` accepts the original image size, kernel size and
optional stride, padding, dilation, boundary, layout, order and index
policy. For an existing direct, non-ceil `Window` use `Patches(window)`.
Both directions share the same spatial incidence relation. Tap and
site order are row-major. Let K denote the number of kernel taps and
R the number of patch sites.

| Order | Batched patch shape |
| --- | --- |
| `columns` | `[N,C*K,R]` as in torch.nn.Unfold |
| `tokens` | `[N,R,C*K]` |
| `channel_taps` | `[N,C,K,R]` |
| `channel_sites` | `[N,C,R,K]` |

A single image omits N. `reorder` converts between the four orders.
Image axis layouts match `Convolution`. An extraction accepts channels-last
strides. Synthesis has only the column tensor and returns a contiguous
image in the chosen logical layout.

Each tap can have a shared or per-channel weight. Supply flat taps or
the kernel dimensions, optionally preceded by C. A binary `enabled`
mask matches the patch grid or its flattened site axis, with the same
batch convention as the image. Disabled columns contribute no values,
weight gradients or normalization terms.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import Patches, taper

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    grid = Patches.resolve((5, 6), (3, 2), stride=(2, 1), order="tokens")
    weight = taper((3, 2), "sine").requires_grad_()
    x = torch.randn(2, 3, 5, 6, requires_grad=True)
    tokens = grid.extract(session, x, weight=weight)
    assert tokens.shape == (2, 10, 18)
    y = grid.fold(session, tokens, weight=weight, normalization="energy")
    torch.testing.assert_close(y, x, rtol=3.e-5, atol=3.e-5)
    y.square().sum().backward()
    assert x.grad is not None and weight.grad is not None
```

The default `sum` fold is the linear transpose of extraction for
fixed weights. `mean` divides by the count of participating taps.
`energy` divides by the sum of squared weights plus the optional
nonnegative `epsilon`. Zero divisors yield zero outputs and zero
derivatives. `coverage` applies both directions to ones to expose the
overlap energy. `estimate(..., fold=True)` checks a synthesis plan.
Omit `fold` for extraction.

`PatchCodec` combines these operations with trainable native linear
analysis and synthesis. The default decoder shares the transpose of
the analysis matrix. `tied=False` adds a separate projection. A fixed
or learned cell-centered flat, sine, Hann or Gaussian window is shared
in both directions. `identity_` installs an identity basis when token
width is at least the patch depth. Exact reconstruction also requires
coverage, energy normalization and zero epsilon. The arbitrary learned
basis need not be invertible.

## Local and global reductions

Specify a kernel for a fixed policy, or `output_size` for adaptive
bins. Fixed stride defaults to kernel size. With scalar sizes and no
rank, the input is batched. A tuple or explicit rank admits an unbatched
image. An adaptive `None` keeps the corresponding axis unchanged.
Mean and RMS can include explicit zero padding in the denominator or
use a positive divisor override. Ceil mode omits windows that start
inside trailing padding. Adaptive bins do not use index tables.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import PoolNd, Pooling

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(2, 4, 5, 7, requires_grad=True)
    soft = PoolNd(session, Pooling("softmax", 3, stride=1), learnable_channels=4)
    peak = Pooling("max", output_size=(2, None), return_indices=True)
    values, indices = peak(session, soft(x))
    assert values.shape == indices.shape == (2, 4, 2, 5)
    assert indices.dtype == torch.int64
    values.sum().backward()
    assert soft.log_temperature.grad is not None
```

Available reductions are max, min, sum, mean, RMS, Lp norm
(`power` in [1,128], default 2), log-mean-exp and softmax-weighted
mean. The last two use temperature one by default. A positive scalar
or per-channel temperature selects the smoothing scale. A learned
temperature is `floor + exp(log_temperature)`. A fixed mask has the
output spatial shape without channels.

`return_indices` applies to extrema. The signed int64 result names
the flattened input site within its channel. Ties prefer the first
tap and disabled or empty windows report −1. Backward recomputes
winners independently of the exported indices. The staging estimate
includes both native output staging and the additional host index
conversion vector on either backend. `PoolNd.from_module`
converts ordinary PyTorch fixed or adaptive maximum and average
modules in one to three dimensions. The native domain requires finite
inputs. Empty windows give zero even for an extremum.

## Reproduce

Use the environment from [the convolution checks](b2_torch_vision.md#reproduce).

```sh
python -W error -m unittest -v test_patches
python -W error "$SRC/tests/python/aigpu_torch/patch_roundtrip.py"
```

The native example exercises overlapping masked patches, energy
normalization, per-channel temperature and adaptive indices in eight
calls per backend. It compares the intermediate values, extrema,
indices and all three gradients against an independent FP64 chain.
