# B2 projected self-attention in PyTorch

Use `aigpu_torch.qkv` for [packed QKV kernels](b2_kernels.md#packed-qkv-normalization-and-learned-rotary-tables)
with differentiable normalization, optional per-head parameters and a
learned rotary table. The following example packs three documents into
two rows and excludes document boundaries from the training targets.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.qkv import (
    AttentionBatch, Documents, Layout, RotaryTable, SelfAttention, Transform,
)

docs = Documents([[3, 2], [4]])
ids = docs.assemble([torch.tensor(d) for d in ([3, 2, 8], [7, 1], [5, 2, 7, 9])])
targets = docs.labels(ids)
assert targets[0].tolist() == [2, 8, -100, 1, -100]

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    rotary = RotaryTable.geometric(4, 4096, trainable=True)
    spec = Transform(Layout(4, 2, 4, grouped=True), normalization="rms",
                     rotation=rotary.rotation, per_head=True)
    model = SelfAttention(session, 16, spec, bias=True)
    batch = AttentionBatch.prepare(docs, rotary=rotary)
    x = torch.randn(2, 5, 16, requires_grad=True)
    y = model(x, batch)
    assert y[1, -1].count_nonzero() == 0
    y.square().mean().backward()
    assert rotary.log_offset.grad is not None
```

## Data and gradients

`Layout(H, K, D, V)` requires H query heads divisible by K key and
value heads. D is the query and key width. V defaults to D. The
projection width is `H*D + K*(D+V)`. Contiguous order stores Q, K,
then V. Grouped order repeats `H/K` query heads, one key head and
one value head. `pack`, `unpack` and `reorder` operate on any packed
axis, including axis zero of an output-by-input weight matrix.

`Transform(layout)` runs on a packed tensor of shape
`[batch, time, channels]`. The kernel adds a scaled packed residual
and bias, unpacks Q, K and V, and optionally applies RMS or layer
normalization separately to each Q and K head. Gains and shifts apply
after normalization. Unit-offset mode adds one to each supplied gain.
An optional final rotation affects just a range of Q and K features.
Disabled tokens produce zeros and contribute no gradients.

* The output can be head-major or token-major. Arithmetic and ABI
  staging use FP32. Outputs follow the packed activation dtype.
  Call `Transform.estimate` with the same arguments to preflight a
  session budget, optionally listing gradient names in `gradients`.
* First derivatives cover input, residual, packed bias, query and key
  gains and shifts, and rotary coefficients. Position IDs and token
  controls are fixed. A loss may consume a subset of Q, K and V.
  Save the session until all backward calls finish.
* `HeadTransform` owns optional affine parameters. `Projection` adds
  a [matrix projection](b2_torch_layers.md) and an optional adapter.
  Import packed or separate Q/K/V tensors with `import_packed_` or
  `import_separate_`. Import affects the base. Export folds adapters
  into independent copies. Store the original configuration alongside
  checkpoints. The head and rotary layers validate metadata on reload.
* `SelfAttention` follows the projection and head transform with
  [attention](b2_torch_kernels.md) and an output projection. These
  remain distinct kernel calls. `with_statistics` also returns
  differentiable row log-normalizers and entropy. Pass a keep mask
  for reproducible dropout. Disabled rows preserve an output residual
  when one is provided.

## Batches and rotation

`Documents.pack_lengths` places complete documents in input order
with right padding. An alignment constraint can preserve large common
block widths at the expense of utilization. `Segment(length, origin)`
selects an initial rotary position per document. The default is zero.
`assemble` and `split` preserve autograd edges. `labels` shifts by
one token within each document, placing the ignore index at all
document ends and padding positions.

`AttentionBatch.prepare` computes active prefixes, a token mask and
optionally a differentiable compact rotary table. For multi-document
rows it compares exact block CSR and dense visibility bytes before
allocating either, using the smaller representation by default.
`max_bytes` covers the serialized attention visibility metadata only.
Block size depends on the common divisors of document lengths.
Both storage modes keep causal or local windows
inside each document. Prefix sinks require one document per row.

Use `RotaryTable.from_config` to reuse an `aigpu_serve.RotaryConfig`
at a fixed context. The serving engine supplies the frequency basis
and magnitude. Apply any separate model-specific logit multiplier to
the attention scale. Each distinct active position occupies one row
regardless of how often it occurs. `window` constructs a contiguous
table for ordinary dense sequences. The host evaluates angles in
double precision. Learned log-frequency offsets start at zero.
Reuse a batch within one graph. Recreate it after each optimizer
update and avoid mutating its tensors.

## Projection shards

```python
import torch
from aigpu_torch.qkv import Layout

layout = Layout(8, 2, 4, grouped=True)
packed = torch.randn(layout.channels, 12, requires_grad=True)
shards = [layout.shard(i, 4) for i in range(4)]
local = [s.split(packed, axis=0) for s in shards]
torch.testing.assert_close(layout.join(local, axis=0), packed)
grads = [torch.randn_like(w) for w in local]
torch.autograd.backward(local, grads)
torch.testing.assert_close(layout.join(grads, axis=0, reduce="sum"), packed.grad)
```

A rank owns contiguous query heads and their corresponding keys and
values. Ranks sharing one KV group receive replicas. The default join
checks equality and takes one copy of the replicated parameters.
Use the sum reduction for partial derivatives. `Projection.head_shard`
creates independent trainable base tensors with the adapter folded in.
`Shard.projection` selects the matching output projection columns.
These are layout and training helpers. Distributed synchronization,
output bias placement and optimizer state are the caller's responsibility.

## Reproduce

Follow the [kernel setup](b2_torch_kernels.md#reproduce). From the
configured RV64 tile build use the matching module and shared library,
with `tests/python/aigpu_torch` on `PYTHONPATH` and `SRC` set to the
source root.

```sh
make -j1 -C tests/libs/aigpu_operators native qkv-host
python -W error -m unittest -v test_qkv_transform test_qkv_attention
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python "$SRC/tests/python/aigpu_torch/qkv_roundtrip.py"
```

The final command compares all three projected streams and all eight
input gradients to independent PyTorch operations using one host session
and then one RV64 SimX session. The document, layout and self-attention
unit tests use the host kernel library. No hardware timing is inferred.
