# Calibrated low-bit projections for PyTorch

`aigpu_torch.weights` packs frozen dense matrices into the portable
[AIGPUW01 format](b2_kernels.md#portable-image-format) and runs
projections directly from the codes on the host or in RV64 SimX.
PyTorch keeps the autograd graph, bias and any trainable low-rank
parameters. The [session](b2_torch_kernels.md) owns native resources.

Build `weights-host native` under `tests/libs/aigpu_operators` as in
the kernel guide. Set `AIGPU_TORCH_LIBRARY` to the absolute path to
`libaigpu_flash_native.so`. Both examples use the host backend, CPU
tensors and `PYTHONPATH=$SRC/python`.

## Fit and retain one matrix

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.weights import Format, Image, Projection, cache_info, pack

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(3, 65, requires_grad=True)
    weight = torch.randn(8, 65)
    policy = Format("nf4", group=32, outliers=1, trials=8, minimum=.5)
    packed = pack(session, weight, policy)
    image = Image.read(session, packed.image.tensor())
    dense = image.unpack(session)
    with image.load(session) as resident:
        compute = Projection(activation="silu", partitions=2)
        y = compute(resident, x)
        torch.testing.assert_close(y, torch.nn.functional.silu(x @ dense.T))
        y.sum().backward()
        assert cache_info(session).avoided_bytes == len(image.data)
    assert cache_info(session).bytes == 0
```

The matrix has shape `[out_features,in_features]`. Floating input
operands use FP32, BF16 or FP16 storage. The kernel returns the
input dtype. Input and matrix arithmetic may independently select
`fp32`, `fp16`, `bf16` or `tf32` rounding. The derivative uses
the reconstructed operands. A non-FP32 input can be rounded once in
workspace with `precast=True`. `partitions` must fit the number of
column groups. The default is one.

For inputs of shape `[...,K]` the output has shape `[...,N]`.
Supply optional bias `[N]`, gate `[...,N]`, residual `[...,N]` and
boolean or binary byte mask `enabled` over exactly the leading axes.
The expression is `activation(alpha * x @ weight.T + bias) * gate +
beta * residual`. Omitted gate means one. Residual scale defaults
to one when a residual is present. The final mask disables both
outputs and gradients. All sources, including disabled rows, must
be finite. There is no gradient for the frozen image.

Use `signed` or `affine` with two through eight bits, or `nf4` and
`e2m1` with four bits. Width is capped at the number of input
features. Exact overrides, per-group scales and zero points, optional
forward and inverse order maps, record alignment, short final groups
and a header all contribute to `layout.nbytes`. A narrow matrix can
use more space than a dense one. `Packed.error` compares reconstructed
and original FP32 coefficients and `rmse` covers the entire matrix.

## Allocate formats to a model

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.weights import Format, allocate, observe, profiles, release

model = torch.nn.Sequential(torch.nn.Linear(64, 48), torch.nn.GELU(),
                             torch.nn.Linear(48, 24))
examples = torch.randn(4, 8, 64)
with observe(model) as observers, torch.no_grad():
    model(examples)
candidates = [Format("signed", 3), Format(), Format("affine", 8)]
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    choice = allocate(session, model, candidates, budget=5000,
                      profiles=profiles(observers), ordered=True)
    assert choice.nbytes <= 5000
    model = choice.install(session, model, rank=4, adapter_scale=.5)
    output = model(examples)
    output.square().mean().backward()
    assert all(layer.up.grad is not None for layer in (model[0], model[2]))
    release(model)
```

Observation hooks record the diagonal of the input Gram matrix and
per-channel peaks without retaining activations. Use representative
examples. For padded sequences collect each `Observer` manually with
a boolean `enabled` mask. Snapshots from multiple workers can be merged
before fitting. Ordering places channels of greater energy first and
uses the original index to resolve ties.

`evaluate` fits all applicable formats and returns sizes, errors and
image digests. For calibrated layers the objective is the sum over
coefficients of squared reconstruction error times mean squared input
in the corresponding channel. Weights are normalized by the largest
channel energy for fitting and rescaled for comparisons across layers.
This diagonal approximation omits channel correlations and cross-layer
effects. With no profiles the score is the squared error sum.

`frontier` solves the resulting multiple-choice knapsack, comparing
the binary scores as exact sums before discarding dominated combinations.
Reported totals round to double. Its budget covers image bytes only. Search
state and transition limits raise `ResourceError`. `materialize` repeats
the selected fits and checks every digest and score. `allocate` combines
these steps. Inspect `records()` and validate a held-out workload before
deploying a choice.

Install at the same canonical module paths from which the calibration
was taken. Installation replaces ordinary `torch.nn.Linear` descendants
in place and returns the new root for a single projection. Shared
references to one module stay shared. Different modules that reference
the same parameter are frozen independently. Install before creating
an optimizer. The bias is copied and frozen unless `train_bias=True`.
A nonzero rank adds `adapter_scale * up @ down` to the scaled base
before activation. `export_linear` returns an ordinary frozen CPU layer
for unfused FP32 semantics. `merge` fits a fresh quantizer to the
adapted matrix. Both exports can change rounding.

## Checkpoints and GPTQ

`image.tensor()` returns an independent CPU byte tensor suitable for
tensor-only storage. Validate the bytes with `Image.read`. A module
state dictionary includes the image and projection settings in
`_extra_state`. Build a matching module and load with
`torch.load(..., weights_only=True)`. The session and resident handles
are process-local. State replacement and eviction invalidate old
leases, so finish pending gradients first.

`GPTQ(rows, cols, group, bits, add_one=False)` imports unsigned bit
patterns from signed or unsigned 32-bit `qweight` and `qzeros`,
positive scales and optional `g_idx`. Use `from_state_dict` with a
prefix ending in a dot for named tensors. The supported packing is
[low bits first](b2_kernels.md#calibration-and-gptq), including
three-bit fields spanning words. External kernel swizzles are outside
this contract. Set `add_one=True` only for stored zero minus one.
`encode` accepts logical unsigned codes and actual zeros. `export`
recovers tensors for compatible affine images. Within-group order can
be canonicalized on reimport while retaining the decoded values.

## Resource lifetime and verification

A session serializes uploads, launches and releases on one worker.
Each load has an independent lifetime. `cache_info` reports live
payload and reuse in this session. `backend=True` reads C counters
that are process-wide for a host library and session-local on RV64.
Avoided bytes count full images reused after the first successful
call, including backward. These counters do not measure bus traffic.
The host staging budget charges host-resident bytes and the device
budget charges device-resident bytes in addition to each call's
estimate. PyTorch parameters, optimizer state, portable images,
statistics, model search data and backend allocator overhead require
separate memory. Keep all operands stable during synchronous calls.

`Linear` loads lazily on first use and retains one copy per bound
session. Rebinding preserves pending graphs on the old session.
Call `release(model)` after differentiation or exit the session.
For a live comparison set `AIGPU_TORCH_MODULE` to the matching
`kernel.vxbin` and select bank-model SimX. The tests additionally
require the [PyTorch plugin](b2_torch.md) and its environment.

```sh
export PYTHONPATH="$SRC/python:$SRC/tests/python/aigpu_torch"
python -W error -m unittest -v test_weights
python -W error "$SRC/tests/python/aigpu_torch/weights_roundtrip.py"
```
