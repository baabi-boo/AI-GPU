# Native attention from PyTorch

Use the [B2 kernel session](b2_torch_kernels.md) and the combined
library and image built from the same revision. The C entry points are
defined in [attention/native.h](../../sw/libs/aigpu_flash/attention/native.h).
The basic call returns only context vectors. The `Attention` object
also supports log-partition and entropy losses.

```python
import os
import torch
from aigpu_torch.kernels import Attention, Rotation, Sequence, Session

torch.manual_seed(5)
q = torch.randn(1, 4, 2, 8, requires_grad=True)
k = torch.randn(1, 2, 5, 8, requires_grad=True)
v = torch.randn(1, 2, 5, 6, requires_grad=True)
cap = torch.tensor(2., requires_grad=True)
sequences = (Sequence.suffix(2, 5),)
rotation = Rotation(pairing="split_half")
table = rotation.table(5, 8)
op = Attention(right=0, left=2, sinks=1, partitions=2, entropy=True)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    plan = op.estimate(session, q, k, v, cap=cap, sequences=sequences,
                       rotation=rotation, rotary=table)
    value = op(session, q, k, v, cap=cap, sequences=sequences,
               rotation=rotation, rotary=table)
    (value.output.square().mean() - .05 * value.entropy.mean()).backward()
    assert session.calls()[-1].footprint == plan
    assert torch.isfinite(cap.grad)
```

## Shapes and positions

The default order is `head_major` with shape `[batch, heads, time,
features]`. Use `token_major` to swap the middle dimensions everywhere,
including in score planes and auxiliary results. Query and key feature
widths match. Value width can differ. Each consecutive group of query
heads shares a KV head. Use equal head counts for ordinary attention.

By default both time axes start at absolute position zero. For a
shorter query suffix, supply a `Sequence.suffix` per batch. Active
lengths are prefixes of the physical axes. A slot can be empty. A
query with no visible key has zero context, logsumexp and entropy.
There is no contribution to derivatives from an empty row.

Left and right bounds are inclusive distances from each query's
absolute position. A missing bound allows all positions in that
direction. Set `right=0` for causal attention. The first `sinks` keys
remain eligible outside the left boundary only. Every eligible pair
must also pass both the optional sparse block test and the visibility
mask. `BlockMask.window` builds a block-level superset. Keep the exact
token window on the operator. Use `from_rows` for sorted unique key
block indices or `from_grid` with a CPU boolean block grid for shared,
batch, head or batch-and-head scope.

## Scores and training

A fixed cosine/sine table can rotate selected features using interleaved
or split-half pairs. The table covers active positions. Scores use the
rotated dot product times `scale` (default inverse square root of query
width) and optional per-head multipliers. Add the optional bias and
per-head slope times the signed key minus query distance. A positive
cap then applies `cap * tanh(score / cap)` before normalization.

Bias, visibility (`mask`) and dropout (`keep`) accept broadcastable
tensors in score order, with the entire key dimension always present.
A `ScorePlane` names the varying axes explicitly when singleton
dimensions are omitted. For example `ScorePlane(b, ("batch",))` uses
one bias vector per batch. Visibility and dropout use boolean or
binary uint8 data. The keep mask multiplies probabilities after softmax,
with an optional multiplier for inverted dropout. The same mask is
saved for backward. Sampling policy belongs to the caller.

The main output uses the query dtype. Optional logsumexp and entropy
are FP32 tensors with the query's leading dimensions, before dropout.
The first-order pullback can combine all three upstreams, including
auxiliary losses alone. It differentiates queries, keys, values, bias,
head scales, slopes and scalar tensors supplied for scale and cap.
Pass numerical constants for fixed scalar settings. Compact biases
receive the sum of contributions from every broadcast row.

Run `python -B -m unittest -v test_kernel_attention` with the PyTorch
test path and native environment set. The standalone
`tests/python/aigpu_torch/attention_roundtrip.py` additionally compares
the same three outputs and eight derivatives on RV64 SimX against an
independent PyTorch graph with split forward, grouped KV heads, rotary
positions, sparse visibility and dropout.
