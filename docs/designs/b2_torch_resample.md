# Rational resampling on B2

The [native interpolator](b2_kernels.md#rational-resampling-and-its-transpose)
accepts `[batch, channels, samples]` signals and returns FP32 samples.
The PyTorch adapter uses an explicit [training session](b2_torch_kernels.md).
Optional lengths restrict each row's source prefix. An empty row returns
zeros. Output counts are computed by integer ceiling division using
the reduced target/source rate ratio.

## Sample grid and parameter derivatives

```python
import os
import torch
from aigpu_torch.audio.resample import Resample, Resampler
from aigpu_torch.kernels import Session

spec = Resample(48000, 16000, window="kaiser", beta=8., rolloff=.96,
                normalization="normalize", padding="reflect")
x = torch.randn(2, 2, 63, requires_grad=True)
lengths = torch.tensor([63, 47])
shifts = torch.tensor([.15, -.25], requires_grad=True)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = Resampler(session, spec, learn_beta=True, learn_rolloff=True)
    y = layer(x, lengths, delays=shifts)
    assert y.shape == (2, 2, 21) and spec.lengths(lengths).tolist() == [21, 16]
    y.square().mean().backward()
    assert shifts.grad is not None and layer.raw_beta.grad is not None
```

`Resampler` also accepts a single vector or a matrix of batch rows.
The sample delay is per record and shared across its channels.
Positive delay moves the interpolation center later by at most half
a source sample. A trainable module uses a sigmoid parameterization
of the continuous rolloff and Kaiser shape. A direct `Resample` call
can instead receive scalar tensors via `rolloff` and `beta`. The
effective coefficients are staged as FP32 descriptor values. A changed
scalar between preparation and invocation invalidates the request.

`center` returns the nominal rational source coordinate for a global
output index. `support` returns the integer source interval covered
by the tap table before boundary extension. Include `delays=True`
when using the shifted table. The support changes discretely.
Derivatives at the sinc support boundary follow the native zero
convention.

## Crop without resetting phase

```python
import os
import torch
from aigpu_torch.audio.conversion import Conversion
from aigpu_torch.audio.resample import Resample
from aigpu_torch.kernels import Session

x = torch.randn(1, 2, 31, requires_grad=True)
spec = Resample(8000, 12000, padding="border")
convert = Conversion(spec, maximum=11)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    plan = convert.plan(session, x)
    assert plan.outputs == 47 and plan.crops == 5
    y = convert(session, x)
    y.sum().backward()
    assert session.stats()["completed"] == plan.calls
    torch.testing.assert_close(y, spec(session, x), atol=0., rtol=0.)
```

Each `OutputRange` is a contiguous interval in the original output
grid. Every crop uses the complete source tensor. `Conversion.plan`
estimates the largest crop fitting both requested directions. When
allowed, on-demand weights replace the table if they reduce the
number of calls or if even one output with a table cannot fit.
The fitting procedure estimates the terminal crop separately so
the reported input and output traffic includes its exact size.
Budget failure occurs before the first native invocation.

Use `blocks` to consume outputs incrementally or the ordinary call
to assemble all crops. The plan covers session staging and device
workspace per invocation. Assembly and retained PyTorch graph memory
are separate. Keep the source and filter controls unchanged through
iteration and backward. Crops share FP32 input and parameter casts.
Individual gradients are FP32 per call, so accumulation order and
roundoff can differ from an uncropped interpolation.

The [tests](../../tests/python/aigpu_torch/test_resample.py) include
large rational coordinates, valid prefixes, exact output grid placement
and budget limits. The [native example](../../tests/python/aigpu_torch/resample_roundtrip.py)
checks input, delay, rolloff and Kaiser derivatives against a separate
dense sinc interpolation matrix on host and RV64 SimX.
