# Packed matrix training in PyTorch

Build the [native kernel library](b2_torch_kernels.md#reproduce) with
`make -j1 -C tests/libs/aigpu_operators native packed-host`. The
`aigpu_torch.packed` interface sends each operand in its own encoding
to a B2 projection. This includes the pullback, which reuses exactly
the forward bytes and independently encodes the incoming derivative.
Matrix operations consume the packed representation directly through
the native tensor reader. Accumulation uses the selected arithmetic
policy and the kernel publishes FP32 results. This API makes no claim
of tensor-core execution or hardware acceleration.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.optim import DynamicScale, Optimizer
from aigpu_torch.packed import Linear, FrozenLinear, fp8
from aigpu_torch.precision import Recipe, report

torch.manual_seed(22)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = Linear(session, 9, 4, recipes=fp8(interval=2), columns=("weight",))
    opt = Optimizer(session, layer.parameters(), algorithm="adamw",
                    dynamic_scale=DynamicScale(initial=16.))
    x = torch.randn(5, 9)
    opt.zero_grad()
    opt.scale(layer(x).square().mean()).backward()
    opt.step()
    print(report(layer))

    # Start a separate adapter over a compact, frozen copy.
    adapted = FrozenLinear.from_linear(session, layer, Recipe("nvfp4"), rank=2)
    adapted(x).square().mean().backward()
    assert adapted.up.grad is not None
```

## Weight choices

* `Linear` keeps PyTorch parameters, optimizer state and optional
  low-rank factors. The default `fp8()` policy gives inputs and weights
  independent E4M3FN histories and the incoming derivative an E5M2
  history. Supply another dictionary of [recipes](b2_torch_precision.md)
  to change individual formats, or an empty dictionary for dense
  staging. `columns` selects column storage for a subset of streams.
* `convert(module, session, ...)` replaces ordinary PyTorch and B2
  dense projections in place, preserving parameter identities, shared
  layers and optimizer references. Use the returned module, including
  when converting a root projection. Conversion rejects projections
  with module hooks, children, additional parameters or buffers.
  Rebuild graphs after conversion. Dense master exports reflect
  the underlying parameters and any folded adapter.
* `FrozenLinear` stores one CPU weight plane, an optional floating
  bias and optional trainable factors. Its state dictionary includes
  verified packed bytes. `from_linear` uses the dense effective matrix
  including any existing adapter, then creates a separate frozen base.
  The new adapter starts at zero contribution. A frozen layer keeps
  the weight encoding even when optional activation casts are off.
  `weight_plane()` returns an independent copy.
* Move parameters before training. Keep CPU records on CPU with
  `torch.load(..., weights_only=True, map_location="cpu")`. Construct
  the same architecture, orientations and recipes before loading.
  Follow normal PyTorch practice of discarding a partially loaded
  model after a state-dictionary error.

## Projection geometry

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.packed import Projection, Stack
from aigpu_torch.precision import Recipe, encode

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    data = torch.randn(3, 5, 17, requires_grad=True)
    weights = Stack(tuple(encode(session, torch.randn(7, 17), Recipe("mxfp4"),
                                 restore=False).rows for _ in range(3)))
    bias = torch.zeros(7, requires_grad=True)
    product = Projection(batches=3, shared=("bias",))
    memory = product.estimate(session, data, weights, bias)
    result = product(session, data, weights, bias)
    result.sum().backward()
    assert result.shape == (3, 5, 7)
    assert torch.equal(bias.grad, torch.full((7,), 15.))
    print(memory)
```

The basic product multiplies flattened rows of the input by a
transposed `[out_features, in_features]` weight. Other leading axes
remain in the result. The low-rank and fused epilogue arguments match
[ordinary operators](b2_torch_kernels.md). An explicit `batches=B`
removes a leading extent B from every operand except names in `shared`.
Each unshared packed operand is a `Stack` of B planes with identical
geometry and orientation. Each plane supplies its own multiplier.
The output always restores the batch dimension. Derivatives of shared
operands include the sum over batches.

The first ordinary tensor in native slot order determines the return
device and dtype. When all inputs are encoded constants the result
is a CPU FP32 tensor. Tensor inputs use dense CPU or host-backed
`aigpu` storage on one device. Prepacked arguments are constants.
Avoid mutating any participating storage during a call or while a
graph retains it. Version checks apply to saved tensors and byte planes.

## Precision streams and resource limits

Pass a `ScaleBank` for the same session to `Projection` or `linear`.
Supported streams are `input`, `weight`, `down`, `up`, `residual`, `gate`
and `upstream`. Every configured input stream requires an ordinary
tensor. Auxiliary biases and gains remain dense. For explicit batches,
each unshared slice advances its stream in order. A shared operand
advances once. Optional `peers` maps a stream to a list of peer absolute
peaks applied to each observation of that stream. Complete each graph
before resetting scales or changing phases.

The first derivative passes through quantization using a surrogate
identity derivative. A configured upstream stream quantizes the
incoming derivative once per backward execution. Failed casts,
matrix calls or narrowing operations leave the histories for that
invocation unchanged. A successful forward retains its observations
if a later backward fails. Casting nonfinite gradients can raise
before a dynamic optimizer's skip logic runs.

Each matrix program checks both forward and requested reverse
footprints before quantization. `Projection.estimate` reports those
per-call limits and the number of packed bytes saved or referenced
for backward. The individual cast calls have separate admission
checks. These limits exclude PyTorch parameters, tensor outputs,
retained autograd state, process overhead and other simultaneous
layers. They do not bound total resident memory.

## Reproduction

```sh
python -B -m unittest -v test_kernel_packed test_packed_layers
python -B "$SRC/tests/python/aigpu_torch/packed_roundtrip.py"
```

The standalone test compares three fixed-scale FP8 training updates
using dynamic loss scaling and SGD momentum with independent PyTorch
casts and optimization. It also checks a shared NVFP4 weight and
bias across two batches. The test uses the C17 host path and RV64
SimX sequentially. Loss evaluation uses the host-backed device.
