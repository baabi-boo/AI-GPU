# Gated delta memories for PyTorch

`aigpu_torch.sequence.Delta` runs the [B2 delta kernel](b2_kernels.md#grouped-gated-delta-rule-and-gated-linear-attention)
through a [kernel session](b2_torch_kernels.md). Use the current
`tests/libs/aigpu_operators` library built with `delta-host native`.
Set `AIGPU_TORCH_LIBRARY` to the shared object. Set `PYTHONPATH`
to include `$SRC/python`. These examples run the host implementation.

## Direct memory updates

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.sequence import Delta, Stream

q = torch.randn(2, 9, 2, 4, requires_grad=True)
k = torch.randn_like(q, requires_grad=True)
v = torch.randn(2, 9, 6, 5, requires_grad=True)
beta = torch.randn(2, 9, 6, requires_grad=True)
op = Delta(normalize_q=True, normalize_k=True, sigmoid_beta=True)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    chunks = Stream(4)
    out = chunks(session, op, q, k, v, beta=beta, final=True)
    assert out.output.shape == v.shape
    assert out.carry().shape == (2, 6, 4, 5)
    (out.output.square().mean() + out.final.square().mean()).backward()
    assert all(x.grad is not None for x in (q, k, v, beta))
```

`q` and `k` have shape `[B,T,G,D]`. The `H` value heads in `v`,
shape `[B,T,H,V]`, share those keys and queries in contiguous groups
of `H/G`. Each enabled token reads and updates one `[D,V]` matrix per
head. Reset first clears the prior state if requested. Disabled tokens
emit zeros, ignore resets and preserve the whole previous state.

1. Optionally divide the query or key by the square root of its
   squared norm plus `epsilon`. The default query scale is `1/sqrt(D)`.
2. Decay the matrix using log retention per head `[B,T,H]` or key
   `[B,T,H,D]`. Direct retention must be nonpositive. With `softplus`
   supply logits and optional `log_a` and `dt_bias` vectors of size `H`.
   The transformed log retention is `-exp(log_a) * softplus(decay + dt_bias)`.
   Optional nonpositive `value_decay` of shape `[B,T,H,V]` contributes
   a separate column term.
3. Subtract the key's prediction from the value. With `additive=True`
   the write uses the original value. Add the outer product of the
   key and this update scaled by `beta`. Use `[B,T,H]` sigmoid logits
   or direct coefficients in `[0,2]`. Without this argument the
   multiplier is one.
4. Read with the scaled query. The optional output gate matches `v`
   and is applied directly or through SiLU.

The activation dtype follows `q` and the returned state is FP32.
All ten floating inputs support first-order derivatives. `checkpoint`
selects internal replay during backward. Zero keeps every needed
state. The default `"auto"` minimizes retained plus replay rows when
a smaller tape is possible. The independent [stream policy](b2_torch_sequence.md)
splits time into separate native calls and can detach state across
internal windows. Floating point results can differ across chunk
boundaries because each carried state rounds to FP32.

## Grouped mixer and incremental decoding

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.sequence import DeltaLayout, DeltaMixer

layout = DeltaLayout(width=12, heads=4, groups=2, keys=3, values=5)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    model = DeltaMixer(session, layout)
    x = torch.randn(2, 7, 12)
    whole = model(x)
    first = model(x[:, :4], final=True)
    last = model(x[:, 4:], state=first.carry(), final=True)
    torch.testing.assert_close(last.output, whole.output[:, 4:], atol=2.e-5, rtol=2.e-5)
    forks = last.carry().select([1, 0, 1])
    assert layout.memory(forks).shape == (3, 4, 3, 5)
```

The mixer projects Q, K, V and the readout gate in group-interleaved
order. A depthwise causal filter runs over Q, K and V. The recurrence
receives separate beta and duration logits. It uses normalized queries
and keys, learned decay and sigmoid writes. Per-head RMS normalization,
a SiLU gate and output projection follow the read. Use `Boundaries` to
restart both the filter and memory at document boundaries.

The shared mixer `State` stores the matrix as `[B,H*D,V]` and a
separate FP32 filter history. `layout.memory` restores the head axis.
The filter history is absent for width one. `select` can repeat a row
to branch a live graph. Use `snapshot` to retain independent, detached
storage. Finish backward before closing the session.

`DeltaLayout.from_config` accepts a local Qwen3-Next configuration
dictionary. `import_weights` and `export_weights` exchange one
linear-attention block under an optional prefix. The default packed
projections are `in_proj_qkvz` and `in_proj_ba` in grouped order.
With `separate=True` use `in_proj_qkv` with all Q rows first, then
all K rows and all V rows, and individual `in_proj_z`, `in_proj_b`
and `in_proj_a` matrices. This interface covers the mixer only.

## Checks

Use Python 3.12, PyTorch 2.9.1+cpu, the [PrivateUse1 plugin](b2_torch.md)
and the matching B2 library. The optional offline model comparison
uses Transformers 4.57.6 and randomly initialized small configurations.

```sh
export PYTHONPATH="$SRC/python:$SRC/tests/python/aigpu_torch"
python -W error -m unittest -v test_delta test_sequence
python "$SRC/tests/python/aigpu_torch/delta_transformers.py"
export AIGPU_TORCH_MODULE="$BUILD/tests/libs/aigpu_operators/kernel.vxbin"
export LD_LIBRARY_PATH="$BUILD/sw/runtime" VORTEX_DRIVER=simx
export VORTEX_DRAM_MODEL=bank VORTEX_CP_POLL_TIMEOUT_S=240
python -W error "$SRC/tests/python/aigpu_torch/delta_roundtrip.py"
```

The last command compares output, state and all ten gradients with
a separate FP64 PyTorch recurrence, first on the host and then with
the compiled RV64 kernel. These checks make no timing or board claim.
