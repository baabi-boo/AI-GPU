# PyTorch gradients for B2 native kernels

`aigpu_torch.kernels` sends explicit operations to the C interfaces
described in [B2 kernels](b2_kernels.md). A session owns the selected
library, one worker thread and optionally one RV64 device handle.
Autograd can perform the backward on a different thread from the
forward. The worker opens the handle, executes all calls serially,
and closes it. All copies and calls are synchronous.

## Reproduce

Use the [PyTorch environment](b2_torch.md) and a configured **RV64
aigpu-b2-tile** build tree with its matching runtime and device libraries.
Use the same checkout, configuration and toolchain for the entire build.
The combined native library links against the Vortex runtime even if you
use only its host entry points. These examples assume a normal in-tree
layout within the external build directory, with `SRC` pointing to the
absolute path of the checkout and `AIGPU_TORCH_PLUGIN` already configured.

```sh
make -j1 -C tests/libs/aigpu_operators native runtime-simx
export LD_LIBRARY_PATH="$PWD/sw/runtime:$LD_LIBRARY_PATH"
export AIGPU_TORCH_LIBRARY="$PWD/tests/libs/aigpu_operators/libaigpu_flash_native.so"
export AIGPU_TORCH_MODULE="$PWD/tests/libs/aigpu_operators/kernel.vxbin"
export VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank VORTEX_CP_POLL_TIMEOUT_S=240
export PYTHONPATH="$SRC/tests/python/aigpu_torch:$PYTHONPATH"
python -B -m unittest -v test_kernel_session test_kernel_training
python -B "$SRC/tests/python/aigpu_torch/operator_roundtrip.py"
python -B "$SRC/tests/python/aigpu_torch/expert_roundtrip.py"
```

The unit tests use the host entry points with the registered plugin. The
two explicit comparisons run a host baseline and an RV64 trial, reporting
forward and gradient differences from independent PyTorch calculations.
The bank memory model is functional simulation. It provides no board
timing evidence.

Only load trusted binaries. Never rebuild them in place during an active
session. Use `Session(library)` for host calls. Pass both paths for RV64.
A missing symbol, admission failure or kernel error fails the operation.
There is no automatic host fallback. Keep the context open through the
last backward call. Do not share across fork or run a second SimX handle
in the same process.

```python
import os
import torch
from aigpu_torch import kernels as b2

torch.manual_seed(272)
x = torch.randn(3, 5, requires_grad=True)
w = torch.randn(4, 5, requires_grad=True)
labels = torch.tensor([1, -100, 2])
with b2.Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    projection = b2.Operator("linear", arithmetic="compensated")
    estimate = projection.estimate(session, x, weight=w)
    scores = projection(session, x, weight=w)
    info = b2.CrossEntropy(smoothing=.1).classify(session, scores, labels)
    info.loss.backward()
    assert info.summary.active == 2
    assert session.calls()[-1].footprint == estimate
    assert x.grad is not None and w.grad is not None
    print(session.stats())
```

## Tensor and storage contract

Use plain dense PyTorch tensors and parameters on a single CPU or
[logical aigpu ordinal](b2_torch.md). CPU inputs need no device plugin.
Moving inputs to an ordinal still stages each call through the host. The
session's module argument determines where the kernel executes. There
is no device-resident training tape between calls.

The worker makes separate contiguous FP32 copies of floating inputs in
FP32, BF16 or FP16. Forward values are cast back to the first operand's
type except that classification loss stays in FP32. The worker promotes
the upstream to FP32, recomputes the forward inside the native pullback
and returns each requested derivative in the associated input's dtype.
This path supports first-order reverse mode. PyTorch checks saved tensor
versions. Callers must avoid concurrent writes to the same storage.
Fixed controls that require gradients are rejected in training mode.

A `Budget` limits each call's staging and RV64 payload bytes separately.
`estimate` uses the C requirements query before any copy or execution.
By default it sizes the pullback when some operands require gradients.
Use `gradients=()` for forward sizing, or supply named inputs for a
specific pullback. Staging includes the contiguous ABI buffers and
temporary arrays, including the operator bridge's private result copies
held during device readback. The limits exclude model storage, output copies on the
original ordinal, allocator overhead, runtime and simulator state.
The call history is bounded. Only admitted executions count as attempted
calls. Each record includes success, selected gradients, reserved bytes
and worker elapsed time.

## Supported training operations

- `linear` projects the last dimension with weights in output-by-input
  order. `down` and `up` are low-rank adapter matrices with a nonzero
  `adapter` multiplier. Use `fma`, `compensated` or `fp64` dot arithmetic.
  The projection and `pointwise` share activation, per-row and per-column
  affine terms, residual and post-activation gating. Use `Activation`
  for a clamp interval or custom ELU and leaky ReLU slopes.
- `normalize` computes LayerNorm or RMSNorm on one or more contiguous
  groups, assigning any remainder to earlier groups. A gain can have a
  unit offset. The residual precedes normalization and gating follows it.
  `softmax` and log-softmax support score scaling, two bias shapes and a
  smooth logit cap.
- `CrossEntropy` takes logits with classes last and either signed int32
  or int64 indices, or nonnegative dense mass targets normalized per
  row. Signed labels are checked before any narrowing. The default
  ignore value is -100 for indices. Smoothing precedes class weighting.
  `none` returns row losses, `sum` returns their sum, `mean` divides by
  active count, `sample_mean` by active sample weight and `label_mean`
  by the sum of active sample times hard-label class weights. The last
  is the default for indices. Dense mass defaults to `mean`. Empty
  denominators yield zero. Gradients cover logits and dense mass.
  Temperature multipliers, biases and weights are fixed. `classify`
  returns double precision aggregates and optional CPU probabilities
  for inspection. These diagnostics have no gradient.
- `ExpertMLP` accepts a [serving gate](b2_serving_experts.md) and three stacks
  of projection weights in expert-by-output-by-input order. Supply all
  three bias matrices together. Token dimensions precede the input
  width. Corrected group scores use a fixed vector. An optional boolean
  or binary uint8 tensor masks tokens. `route` also returns detached CPU
  indices, effective weights and accepted counts. Gradients differentiate
  the frozen top-k selection and capacity decision. Passing the input
  object itself as residual fuses both derivative paths. With a frozen
  projection and trainable bias the required matrix adjoint is private
  scratch.
