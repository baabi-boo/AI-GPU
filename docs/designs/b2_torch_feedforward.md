# Native feed-forward blocks for PyTorch

`aigpu_torch.feedforward` maps one pre-normalized residual branch to a
sequence of B2 operations behind one native call. See the
[kernel contracts](b2_kernels.md) for runner and arithmetic details.
With a device module the intermediate normalized features, hidden
projections, activation derivatives and normalization statistics live
in the RV64 allocation. Only the requested results cross the C boundary.

## Learnable layers and mask replay

```python
import os
import torch
from aigpu_torch.feedforward import Block, Dropout, FeedForward, Partition
from aigpu_torch.kernels import Session

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    op = FeedForward(normalization="rms", unit_offset=True, checkpoint=True)
    block = Block(session, 12, 24, spec=op, dropout=Dropout(.1, .15),
                  bias=True, channel_scale=.02, partition=Partition(max_tokens=4))
    x = torch.randn(2, 5, 12, requires_grad=True)
    plan = block.estimate(x, residual=x)
    assert plan.calls == 3 and plan.tail.rows == 2
    masks = block.sample(x)
    y = block(x, residual=x, masks=masks)
    torch.testing.assert_close(y, block(x, residual=x, masks=masks))
    y.square().mean().backward()
    print(plan.peak_staging, plan.peak_device)
```

Use independent Bernoulli masks on hidden and branch outputs. The
dropout multipliers compensate for the expected number of kept entries.
They never rescale the residual. An optional boolean `enabled` operand
matches the leading dimensions and suppresses both branch and residual
on inactive tokens. In evaluation, neither dropout mask applies.
`estimate` constructs shape-only mask views without advancing a generator.

The functional `FeedForward` operator also accepts ordinary, ungated
MLPs. Supply input, gate matrix and down matrix followed by the optional
up matrix. The three matrices have dimensions [hidden, input],
[output, hidden] and [hidden, input]. Set `normalization` to `layer` or
`rms` for pre-normalization, or `linear` for an optional affine transform
without normalization. Clipping precedes activation and the up shift.
Clipped derivatives vanish at either bound, including equality.
`gate_max_only` keeps the negative tail. The scaled sigmoid in SiLU
applies to the gate before its multiplication by the up branch.

## Existing B2 modules

```python
import os
import torch
from aigpu_torch.feedforward import Block, fused_gated
from aigpu_torch.kernels import Session
from aigpu_torch.nn import GatedMLP, Normalization

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    norm = Normalization(session, 8, rms=True)
    mlp = GatedMLP(session, 8, 16)
    x = torch.randn(3, 8)
    block = Block.from_gated(mlp, norm=norm, share=True)
    assert block.down_proj.weight is mlp.down_proj.weight
    y = fused_gated(mlp, x, norm=norm, residual=x)
    torch.testing.assert_close(block(x, residual=x), y)
    y.sum().backward()
    assert norm.weight.grad is not None
```

`fused_gated` accepts plain B2 FMA projections and a single-group
normalization on the same session. `Block.from_gated` copies parameters
by default. When sharing parameters, move the modules to their final
device before sharing and construct the optimizer after conversion.

Set `Options(fused_mlp=True)` on the [decoder](b2_torch_decoder.md)
to use fusion without changing its checkpoint layout. The decoder
includes post-attention normalization and the residual for dense
layers. In routed layers only the shared expert MLP is fused. The
router still receives the same normalized input as the expert stacks.
Use `mlp_partition` and `recompute_mlp` to limit this path's workspace.
Rounding can differ from a composition of separate operators because
the hidden features stay in the kernel instead of passing through a
narrow activation dtype.

## Memory and gradients

`Partition` admits both a forward and the requested pullback before
executing any tile. It chooses the largest fitting row count and checks
the final partial tile. When keeping the hidden derivative planes needs
more calls than replaying hidden slopes, `allow_recompute=True` permits
the latter. Shared trainable parameters widen once before subdivision so
opposite FP16 partial gradients can cancel before narrowing. Staging
includes a private result area until every derivative has been produced.
Shape views, framework masks, casts, concatenated output and autograd
storage outside the call are outside the session budget. Derivatives
are first order. PyTorch version counters protect saved masks and
weights until the recomputed pullback.

Use the [PyTorch kernel setup](b2_torch_kernels.md#reproduce), matching
native binaries and `tests/python/aigpu_torch` on `PYTHONPATH`.

```sh
make -j1 -C tests/libs/aigpu_operators ffn-host native
python -W error -m unittest -v test_feedforward
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank VORTEX_CP_POLL_TIMEOUT_S=240 \
  python "$SRC/tests/python/aigpu_torch/ffn_roundtrip.py"
```
