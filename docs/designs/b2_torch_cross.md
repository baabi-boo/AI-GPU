# Fused cross-attention in PyTorch

The [native grouped operator](b2_kernels.md#projected-cross-attention)
accepts query and memory activations, projects all inputs, performs
masked attention and returns the projected output. With first-order
autograd, one more native request computes the requested derivatives.
Each request has private input and result storage. Use the
[training ABI setup](b2_torch_kernels.md) to build the matching library,
kernel and PyTorch device plugin. The examples below use CPU tensors
and the host library. Keep the session open through backward.

## Share one memory across a batch

```python
import os
import torch
from aigpu_torch.cross import Attention, CrossAttention, Partition, Visibility
from aigpu_torch.kernels import Session

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    spec = Attention(shared=True, normalize_input=True, normalize_memory=True)
    layer = CrossAttention(session, 8, 4, memory_width=6, groups=2, spec=spec,
                           slopes=True, learn_temperature=True, layer_scale=.1,
                           partition=Partition(max_queries=2))
    x = torch.randn(2, 3, 8, requires_grad=True)
    memory = torch.randn(1, 5, 6, requires_grad=True)
    masks = Visibility.lengths(torch.tensor([2, 3]), torch.tensor([4, 5]),
                               query_capacity=3, key_capacity=5)
    plan = layer.estimate(x, memory, residual=x, visibility=masks)
    assert plan.calls == 2
    y = layer(x, memory, residual=x, visibility=masks)
    assert y[0, 2].count_nonzero().item() == 0
    y.square().mean().backward()
    assert x.grad is not None and memory.grad is not None
```

Both inputs are batch-first. The shared memory can have exactly
one batch entry and each example still has its own key mask. Within
a query all attention heads share the pairwise visibility mask.
`Visibility.segments` restricts queries to keys with matching document
IDs. It allocates a dense boolean matrix up to its pair limit.
`Visibility.intersect` combines restrictions. Positive entries allow
attention. A disabled query suppresses the entire result. A valid
query with no keys has zero context, so output bias and any residual
still apply.

The query position for row `t` is `t + offset`. Left and right windows
are inclusive distances. `Attention(right=0).aligned(q,k)` gives
suffix-aligned causal attention. Dropout masks have order
`[batch, queries, heads, keys]` and follow the softmax. Call
`sample_keep` once and pass `keep=` on each training replay. An
estimate uses an expanded placeholder without advancing the RNG.
The two optional RMS normalizations precede projection. The module
exponentiates its trainable log head scales before submission.

## Copy a PyTorch module

```python
import os
import torch
from torch import nn
from aigpu_torch.cross import CrossAttention, Visibility
from aigpu_torch.kernels import Session

original = nn.MultiheadAttention(8, 2, kdim=6, vdim=6, batch_first=True)
x = torch.randn(2, 3, 8)
m = torch.randn(2, 4, 6)
ignored = torch.tensor([[False, False, True, True], [False] * 4])
mask = Visibility.blocked(batch=2, query_count=3, key_count=4,
                          key_padding_mask=ignored)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    fused = CrossAttention.from_multihead(session, original)
    expected = original(x, m, m, key_padding_mask=ignored, need_weights=False)[0]
    torch.testing.assert_close(fused(x, m, visibility=mask), expected)
```

Conversion copies matrices and biases into independent parameters.
The output is the attention result alone. Import requires ordinary
batch-first MHA without extra tokens, tied parameters, hooks or
parametrization. Key and value must come from the same tensor.
The helper translates negative key padding and shared rank-two
boolean attention masks. Its rank-three extension accepts one mask
per batch element. Per-head visibility and additive score biases
are unsupported. Use the explicit `Attention` operator with its
six required tensors for custom projections. Optional gain, slope,
bias, head and layer scales and residual support gradients.
The arithmetic uses the native floating-point rules behind FP32
ports. The returned tensor has the query activation type.

## Memory budget

`Partition` searches successively halved batch sizes and the largest
admitted query count for each size. It may consider recomputing the
projections. It prefers fewer launches, then stored projections.
Each block retains complete softmax rows. It trims memory by the
window bounds, preserving relative positions through a signed offset
adjustment. An empty intersection retains one masked site. A plan
bounds a single job, including the requested backward pass, before
the first launch. Caller tensors, gathered outputs, full dropout
masks and PyTorch autograd storage are separate. Tiled accumulation
of shared parameters can differ by roundoff. Shape estimates do
not inspect data values. The inputs must be finite.

## Verification

```sh
export PYTHONPATH="$SRC/python:$SRC/compiler:$SRC/tests/python/aigpu_torch"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -W error -m unittest -v test_cross
python -W error "$SRC/tests/python/aigpu_torch/cross_roundtrip.py"
```

The second command registers the local device plugin and runs both
the host and RV64 SimX paths. It compares a grouped, capped,
windowed and normalized example with shared memory and an empty row
to eager CPU PyTorch, including all sixteen gradients. The module
import and partition searches have separate host tests.
