# Spatial training operators on B2

Use an explicit [kernel session](b2_torch_kernels.md) over the
[spatial C interfaces](b2_kernels.md). Build a native library and
module from the same tree. Choose the host library alone for host
execution, or supply the module for RV64. The session stays open
through backward. The Python interface stages contiguous FP32 values
and binary controls. It returns the image in the input dtype. FP16 and
BF16 parameter gradients are cast back to the original dtype. Only
first-order derivatives are supported.

## Convolutions

`Convolution` infers spatial rank from PyTorch filter axes. Shapes
are `[N,C,*spatial]` or `[C,*spatial]`. The default layout preserves
PyTorch channels-last **strides** on a batched four- or five-dimensional
input that is exclusively contiguous in this format. Explicit
`layout="channels_last"` instead means channels are the last logical
axis for images, residuals and results. Filters retain the standard
PyTorch order in all cases.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import Convolution

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(2, 4, 7, 6, requires_grad=True)
    w = torch.randn(6, 2, 3, 2, requires_grad=True)
    op = Convolution(stride=(2, 3), padding="same", groups=2,
                     boundary="reflect", algorithm="indexed")
    y = op(session, x, w)
    reverse = op.adjoint(x.shape[2:], w.shape[2:])
    probe = torch.randn_like(y)
    dx, = torch.autograd.grad(y, (x,), probe)
    torch.testing.assert_close(reverse(session, probe, w), dx)
```

`Window.resolve` computes direct and transposed output extents using
integer arithmetic. Specify symmetric padding per axis, explicit
`((top,bottom),(left,right))` pairs in spatial order, or `"valid"`.
Direct `"same"` and `"same_lower"` each give the ceiling of the input
size divided by stride. They place the extra unit of odd padding at
the trailing and leading edge respectively. Supported boundaries are
zeros, replicate, reflect and circular. Reflection pads must be
smaller than the corresponding unpadded dimension. The adjoint gathers
all reflected or repeated contributions to each original site.

A transpose accepts `output_padding` below stride, or `output_size`
to select an exact spatial extent with the same direct relation.
A full requested shape also validates batch and channel counts. The
optional output terms compute
`activation(alpha * convolution + bias) * gain + beta * residual`.
Alpha and beta default to one. Supported activations are identity,
ReLU, SiLU, GELU, tanh-approximated GELU, sigmoid and squared ReLU.
A binary `enabled` mask omits the channel axis. Disabled sites have
zero value and cotangent. Use `adjoint` only for the linear part
with no bias, gain, residual or mask.

`algorithm="direct"` evaluates taps on demand. Indexed mode requests
coordinate tables. Nonzero boundaries also require tables for reverse
traversal. Lowered mode materializes FP64 patches and only supports the
direct operation. `estimate` checks native element counts, workspace,
staging and device requirements for the requested gradient set.
`gradients=()` requests the forward alone.

## Parameters and partitions

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import ConvNd, Tiles, fold_batch_norm

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    old = torch.nn.Conv2d(4, 6, 3, padding=1, groups=2)
    layer = ConvNd.from_module(session, old, share=True)
    x = torch.randn(2, 4, 8, 7, requires_grad=True)
    policy = Tiles(batch=1, spatial=(4, 4))
    args = layer.spec, x, layer.weight, layer.bias
    plan = policy.plan(session, *args)
    assert plan.calls == 8
    y = policy(session, *args)
    torch.testing.assert_close(y, old(x), rtol=3.e-5, atol=3.e-5)
    y.square().mean().backward()
    assert old.weight.grad is not None
    norm = torch.nn.BatchNorm2d(6).eval()
    fused = fold_batch_norm(layer.eval(), norm)
    torch.testing.assert_close(fused(x), norm(old(x)), rtol=3.e-5, atol=3.e-5)
```

`ConvNd` accepts a tuple kernel size or an explicit rank for a scalar
size. `from_module` accepts plain PyTorch 1D, 2D and 3D direct and
transposed convolutions, copies by default and preserves frozen
parameters. `share=True` retains parameter identity. Export rejects
fused terms, logical channel-last axes and unrepresentable borders.
`fold_batch_norm` creates a frozen copy for batched inference with a
logical channel axis at dimension one, as required by BatchNorm.
PyTorch channels-last strides remain supported in preserve mode.
It combines affine parameters and running statistics in host FP64.
The output has no additional residual input or mask. Casting the
combined parameters and removing intermediate rounding can change
low-precision results.

`Tiles` first asks the library to admit each distinct forward and
requested pullback. It can partition batches, groups and filters per
group. Direct zero-padded convolutions can split spatial axes where
the extreme windows overlap the input. Each crop includes its required
halo. Native calls retain the selected algorithm. The adaptive planner
halves independent dimensions until the session admits the partition
or no legal split remains within `max_calls`. It is a bounded heuristic.
Use `adaptive=False` to request an explicit partition.

The reported peaks are per-call kernel resources. PyTorch separately
owns the original tensors, slices, autograd graph and joins. Shared
gradients accumulate in FP32. Their reduction order can differ from
a whole-image pullback. No native output is copied into a caller-owned
destination during planning or execution.

## Reproduce

Use the [PyTorch plugin](b2_torch.md) with Python 3.12 and PyTorch
2.9.1+cpu. Point `SRC` at the source and `BUILD` at a configured
RV64 B2 tile build with the native library and SimX runtime.

```sh
export PYTHONPATH="$SRC/python:$SRC/tests/python/aigpu_torch"
export AIGPU_TORCH_LIBRARY="$BUILD/tests/libs/aigpu_operators/libaigpu_flash_native.so"
export AIGPU_TORCH_MODULE="$BUILD/tests/libs/aigpu_operators/kernel.vxbin"
export LD_LIBRARY_PATH="$BUILD/sw/runtime" VORTEX_DRIVER=simx
export VORTEX_DRAM_MODEL=bank VORTEX_CP_POLL_TIMEOUT_S=240
python -W error -m unittest -v test_conv
python -W error "$SRC/tests/python/aigpu_torch/conv_roundtrip.py"
```

The native example compares a grouped encoder and tied transposed
decoder with an independent FP64 PyTorch chain. It checks both outputs
and five derivatives on the host and in RV64 SimX. The operator path
uses explicit staged transfers and makes no board or speed claim.
