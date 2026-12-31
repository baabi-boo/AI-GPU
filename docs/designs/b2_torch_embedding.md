# B2 vocabulary tables in PyTorch

Build the [native kernel library](b2_torch_kernels.md#reproduce) with
`make -j1 -C tests/libs/aigpu_operators native embedding-host`. The
`aigpu_torch.embedding` package binds the same C17
[embedding routines](b2_kernels.md#embeddings-and-variable-length-bags)
on CPU and RV64 SimX. CPU and logical `aigpu` tensors select the
destination. The session selects the execution engine.

## Train a weighted bag

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.embedding import EmbeddingBag, RowWiseAdagrad

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = EmbeddingBag(session, 23, 7, sparse=True, padding_idx=0, mode="sum")
    opt = RowWiseAdagrad(layer.weight, lr=.05, max_grad_norm=1.)
    tokens = torch.tensor([0, 3, 2, 3, 2])
    starts = torch.tensor([0, 2, 2])
    rate = torch.tensor([0., 1., .5, .5, .5], requires_grad=True)
    opt.zero_grad()
    pooled = layer(tokens, starts, rate)
    pooled.square().mean().backward()
    assert rate.grad[0] == 0 and pooled[1].count_nonzero() == 0
    assert opt.step().rows == 2
```

`Embedding` and `EmbeddingBag` accept the session first. The functional
forms `embedding` and `embedding_bag` take a session, indices, weight
and optional bag offsets. Pass a matrix of equal-size segments without
offsets or a flat vector with monotone starts. `include_last_offset`
requires an explicit terminal boundary equal to the number of tokens.
Sample weights apply only to sums. Maxima select the first valid
occurrence independently for every feature. Empty and all-padding
segments produce zeros. Plain lookup preserves the stored padding
value, suppressing its table gradient. A negative padding index counts
from the end of the vocabulary. Token IDs must always be nonnegative.

* `from_pretrained` shares tensor storage and freezes the table by
  default. `convert(module, session)` replaces ordinary embedding
  children in place while preserving parameter objects, ties and
  aliases. Use its return value for a root embedding. Convert before
  graph capture. Conversion rejects modules with hooks, additional
  parameters, children or buffers.
* The C17 entry point stages FP32 table and sample values, or the
  payload and scales of a packed CPU plane. The autograd activation
  follows the dense table dtype, or FP32 for a packed base. Derivatives
  return in the corresponding leaf dtype. Keep the session alive
  through first-order backward. Higher derivatives are unsupported.
* `scale_grad_by_freq` divides each table row contribution by the
  global number of nonpadding occurrences of its ID in **this call**.
  This includes every segment. It does not scale sample derivatives.
  This rule also applies to max winners and sparse updates. PyTorch
  can reject these combinations or apply different bag conventions.
* `max_norm` computes a checked preview, writes referenced dense
  rows in the original dtype, then reads the rounded table. This
  includes referenced padding rows. Clipping is a state change outside
  autograd. A later failure after publication does not undo clipping.
  The backward pass saves a private snapshot for this mode. Clone the
  table before any other differentiable use that needs its old values.

## Compact gradients

`estimate` returns a staging and device budget, without reading token
values. `evaluate` returns FP32 output, a report, and the requested
optional results without changing the source. Ask for pooling winner
positions with `winners=True` in max mode. Positions are flattened token
indices, with −1 for missing values. Pass `Renorm` for a separate list
of replacements. Use `renorm_` to publish directly to a dense table.
Statistics distinguish unique active IDs from all referenced IDs,
including padding. Supplying a gradient requires matching `Derivatives`.

```python
import os
import torch
from aigpu_torch.embedding import Derivatives, Rows, RowWiseAdagrad, evaluate
from aigpu_torch.kernels import Session

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    weight = torch.randn(40, 8)
    parts = []
    for ids in ([1, 2, 1], [2, 9]):
        result = evaluate(session, torch.tensor(ids), weight,
                          upstream=torch.ones(len(ids), 8),
                          derivatives=Derivatives(table=True, sparse=True))
        parts.append(result.table_gradient)
    merged = Rows.combine(parts)
    assert merged.indices.tolist() == [1, 2, 9]
    assert merged.partition(2, 7).indices.tolist() == [0]
    opt = RowWiseAdagrad(weight)
    opt.step(merged)
    print(opt.state_bytes)
```

* `Rows` contains sorted, unique row IDs and detached feature vectors.
  Its `combine` operation sums compact contributions in FP64 on the
  CPU and returns FP32 rows. An optional mean divides by the full
  input count, including absent contributions. Use `partition` to
  rebase IDs to a contiguous shard. `replace_` writes replacements
  and `add_` accumulates deltas. Both validate results before writing.
* Sparse COO autograd requires CPU tables. Use explicit `Rows` for
  logical devices. `RowWiseAdagrad` operates on one leaf and accepts
  its sparse gradient, a supplied COO tensor or compact rows. It
  promotes COO values to FP64 before coalescing duplicate IDs,
  optionally clips the global L2 norm, and
  adds each row's mean squared gradient to its own FP32 accumulator.
  The update divides the gradient by the new square root plus epsilon
  and multiplies by `lr / (1 + previous_steps * lr_decay)`.
  The host performs the optimizer arithmetic in FP64. Storage is four
  bytes per vocabulary row plus temporary space for touched rows.
  Empty steps do not advance the counter. Save `state_dict()` alongside
  the table. Use one writer and synchronize updates with all readers.
* `FrozenEmbedding.from_embedding(session, layer, recipe, rank=…)`
  encodes a fixed vocabulary with the [precision API](b2_torch_precision.md).
  It supports row or column storage and an optional factorized adapter.
  Pooling factors before projection works for sum and mean. Max mode
  requires rank zero. Checkpoints retain the CPU plane independently of
  parameter dtype and device. `effective_weight()` expands it for export.
  Half-precision reductions may round before projecting the adapter.

## Reproduce

Set the plugin and native library paths from the kernel guide. Include
`tests/python/aigpu_torch` in `PYTHONPATH`. From the configured build,
run the tests with the source root in `SRC`.

```sh
python -W error -m unittest -v test_kernel_embedding test_embedding_layers
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python "$SRC/tests/python/aigpu_torch/embedding_roundtrip.py"
```

The second command also requires `AIGPU_TORCH_MODULE` pointing at the
matching `kernel.vxbin` and the runtime libraries on `LD_LIBRARY_PATH`.
It compares three sparse updates, sample derivatives and an NVFP4
max-pooling pullback against dense CPU PyTorch. Each session chooses
one engine. This is functional pre-silicon evidence.
