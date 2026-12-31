# Standard PyTorch image layers on B2

The eager dispatcher runs ordinary `torch.nn` and `torch.nn.functional`
image operations through the native B2 training library. The model keeps
its parameter objects, hooks and state dictionary. The
[device plugin](b2_torch.md) still supplies synchronous tensor storage and
its explicit list of host reference operations. Only the calls in the
dispatch catalog enter the [kernel session](b2_torch_kernels.md).

## Train a standard module

Register the plugin once in the process. Pass a trusted local native
library to run on the host. Supply its paired RV64 module as the second
`Session` argument to execute the selected operations in SimX.

```python
import os
import torch
from torch import nn
import aigpu_torch
from aigpu_torch.dispatch import Log, bind
from aigpu_torch.kernels import Session

aigpu_torch.register()
model = nn.Sequential(
    nn.Conv2d(3, 4, 3, padding=1),
    nn.SiLU(),
    nn.AvgPool2d(2),
).to("aigpu")
image = torch.randn(2, 3, 8, 8).to("aigpu")
log = Log()
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    with bind(session, log=log):
        output = model(image)
    output.square().mean().backward()
    assert model[0].weight.grad.shape == (4, 3, 3, 3)
    assert session.stats()["pullbacks"] == 2
    assert log.stats()["operations"] == {"avg_pool2d": 1, "convolution": 1}
```

`bind` selects the current logical device at entry. Pass an ordinal or an
explicit `aigpu` device to target a different one. It leaves the PyTorch
current device unchanged. Scope exit restores the previous mapping. Keep
the session open through backward, which uses the session captured during
the forward pass. Nest `suspend(device)` to reject accidental forward calls
for just that ordinal. There is no implicit CPU fallback.

## Installation and concurrency

Import and `operators()` leave PyTorch registration unchanged. The first
`bind` calls `install()` if needed. Installation checks all functional
schemas and both private keys before registering handlers. It rejects
conflicts and uses PyTorch's library teardown on a failed installation.
Successful installation lasts for the process lifetime. For concurrent
programs, call `install()` once during initialization before invoking
operations in workers. A registered native route with no active session
raises an error. CPU and other backend keys remain unchanged.

Bindings follow Python contexts. New threads need their own scope.
Async tasks inherit the context at creation, so join tasks before closing
their session. Sharing a session serializes native calls on its owner
thread. A model using several logical devices can bind independent
sessions. A single operator requires all its tensors on one device.

```python
import os
import torch
import aigpu_torch
from aigpu_torch.dispatch import active_session, bind, install
from aigpu_torch.kernels import Session

aigpu_torch.register()
library = os.environ["AIGPU_TORCH_LIBRARY"]
assert "convolution" in install()
with Session(library) as first, Session(library) as second:
    with bind(first, 0):
        with bind(second, 0):
            assert active_session(0) is second
        assert active_session(0) is first
```

## Coverage and limits

| Public call | Native work and constraints |
|---|---|
| Conv1d, Conv2d, Conv3d and their transposes | [Grouped convolution](b2_torch_vision.md), matching floating operand types and output padding smaller than stride |
| AvgPool and MaxPool | [Fixed windows](b2_torch_patches.md), positive divisor overrides and finite sampled maxima |
| AdaptiveAvgPool and AdaptiveMaxPool | Adaptive bins, including repeated-bin gradients and first-winner indices |
| MaxUnpool | [Indexed reconstruction](b2_torch_resize.md), unique in-range indices |
| Fold and Unfold | 2D column extraction and overlap sums |
| Upsample and interpolate | Nearest, nearest-exact, linear, bilinear, bicubic and trilinear, including antialiased 2D linear and cubic without aligned corners |
| affine_grid and grid_sample | [Batched images and volumes](b2_torch_grid.md), with bicubic restricted to 2D |
| BatchNorm and InstanceNorm | [Channel statistics](b2_torch_channel.md) through `native_batch_norm`, with optional running buffers |

The standard BatchNorm module increments its batch counter before
entering the dispatcher. A rejected native call leaves that increment
in place. The handler snapshots running statistics, then publishes
the updated mean and variance together after successful training.
The ATen InstanceNorm composite manages its own per-instance expansion
and reduction. Serialize writes to shared running state. For a native
module that also controls the counter update, see [model preparation](b2_torch_models.md).

One-dimensional pooling can reach the 2D primitives through PyTorch
composites. PyTorch may decompose a global average into a reference mean.
`Log` reports the actual default ATen overloads reached. Composite
wrappers, SiLU and other reference operations do not appear in this log.
Use `session.calls()` to inspect native storage budgets, backward
recomputation and timing. `Log(capacity=0)` retains aggregate dispatch
counts only. Entries with tensor metadata retain no tensor references.

For a fractional resize, set `recompute_scale_factor=True` when floor
rounding changes the sampling lattice. Input and result shapes must be
concrete and nonempty. Nearest-neighbor resizing checks ATen's FP32
source index against the rational B2 map per axis. When floors differ,
a shared pixel field drives native grid sampling, including the input
pullback. Nearest grid sampling converts normalized positions to FP32
pixels before the tie decision. Nearest spatial axes are bounded by
2^24 for exact integer storage. The native arithmetic contract uses finite FP32
staging with FP16 and BF16 boundary conversion. First derivatives are
available. The handlers target eager PyTorch 2.9.1. They do not install
out variants, graph decompositions or second derivatives.

## Reproduce

Set up the [configured native environment](b2_torch_vision.md#reproduce)
and `AIGPU_TORCH_PLUGIN`. Run the following in a fresh Python environment.

```sh
python -W error -m unittest -v test_dispatch
python -W error "$SRC/tests/python/aigpu_torch/dispatch_roundtrip.py"
```

The executable compares the image, input gradient and three parameter
gradients with an FP64 CPU model. It checks four forward dispatches and
four native pullbacks per backend. Results describe local execution only.
