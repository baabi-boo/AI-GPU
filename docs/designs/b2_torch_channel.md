# Spatial normalization on B2

`aigpu_torch.channel` binds the native channel kernels to
[PyTorch autograd](b2_torch_kernels.md). Use `ChannelNorm` for an
explicit calculation and `ChannelNormNd` for a module with persistent
buffers. Both accept an open host or RV64 kernel session and support
first derivatives.

## Normalize a masked batch

```python
import os
import torch
from aigpu_torch.channel import ChannelNorm, Population
from aigpu_torch.kernels import Session

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(2, 3, 4, requires_grad=True)
    enabled = torch.tensor([[True, False, True, True],
                            [True, True, False, False]])
    old = Population(torch.zeros(3), torch.ones(3))
    spec = ChannelNorm("batch", activation="silu", partitions=2)
    result = spec(session, x, population=old, momentum=.1, enabled=enabled, save=True)
    assert result.statistics.mean.shape == (3,)
    assert result.updated.variance.shape == (3,)
    assert old.mean.count_nonzero() == 0
    result.output.sum().backward()
    assert x.grad.transpose(1, 2)[~enabled].count_nonzero() == 0
```

A site consists of the channels at one spatial position in one image.
A binary `[N,*spatial]` mask selects whole sites. The module accepts
zero to three spatial dimensions. Feature axes are `[N,C,*spatial]`,
or `[N,*spatial,C]` with `layout="channels_last"`. The default preserve
mode also recognizes PyTorch channels-last strides with logical
channel-first axes. Disabled sites contribute neither statistics nor
gradients. The output at a disabled site is zero even with a residual.

| Mode | Reduction | Saved statistics |
|---|---|---|
| `batch` | All enabled sites for a channel | `[N_channels]` |
| `instance` | Enabled sites for a channel in one image | `[N,C]` |
| `group` | Enabled sites and channels within one group of an image | `[N,groups]` |
| `frozen` | Supplied population mean and variance | `[C]` |

A grouped RMS calculation sets the mean to zero and normalizes the
second moment. Otherwise the calculation subtracts the mean, divides
by the square root of population variance plus `eps`, applies optional
channel weights and bias, adds an optional full residual and evaluates
the configured activation. Supported activations are identity, ReLU,
SiLU, GELU and tanh-approximated GELU.

`save=True` returns the FP32 mean and inverse standard deviation used
in each record. Empty records have zero saved values. Updates and
saved statistics are detached. They have separate storage in the
resource estimate even when native backward recomputes the results.
The default partition count groups up to 256 observations per partial
until it reaches 256 partitions. For explicit partitioning choose a
positive count at most 256 and no larger than the reduction extent.

## Manage running statistics

In batch and instance modes pass a `Population` together with
`momentum` to request updated means and unbiased variances. Instance
mode averages the per-instance estimates over nonempty images.
A single active observation in an updated record is an error because
an unbiased variance is undefined. Empty populations leave the
running vector unchanged. In frozen mode provide just the population.
Both supplied vectors may receive derivatives in this mode.

```python
import os
import torch
from aigpu_torch.channel import ChannelNormNd
from aigpu_torch.kernels import Session

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    original = torch.nn.BatchNorm2d(3, momentum=None)
    model = ChannelNormNd.from_module(session, original)
    image = torch.randn(2, 3, 4, 5, requires_grad=True)
    train = model(image)
    torch.testing.assert_close(train, original(image))
    model.eval()
    predicted = model(image)
    predicted.square().mean().backward()
    standard = model.export()
    torch.testing.assert_close(standard(image), predicted)
    assert model.num_batches_tracked.item() == 1
```

The module updates running buffers in training mode, including under
`no_grad`. Batch mode supports cumulative updates with `momentum=None`.
An entirely masked batch does not advance the counter. Instance mode
leaves the counter unchanged. Evaluation without tracked statistics
continues to reduce the input. With tracking enabled, evaluation
takes a private copy of the state for its graph. Later training calls
can safely publish new estimates before that graph runs backward.

A module serializes its own forward calls. Updating layers with shared
buffers concurrently is unsupported. Tracking checks storage aliases,
counter range, versions and representability of both updates before
writing either vector. `from_module` and `export` copy state by default.
Use `share=True` to preserve object identity. Export requires an ordinary
PyTorch configuration without fused activation, logical channel-last
axes or RMS. Converted instance layers also accept an unbatched input.

## Reproduce

Use the [configured environment](b2_torch_vision.md#reproduce) with
the channel-normalization symbols and matching kernel image.

```sh
python -W error -m unittest -v test_channel
python -W error "$SRC/tests/python/aigpu_torch/channel_roundtrip.py"
```

The round trip compares a masked training update followed by a
population-based evaluation and their combined gradients against
a separate FP64 PyTorch calculation. Host and RV64 SimX runs each
use four native calls. They make no hardware or performance claim.
