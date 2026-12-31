# PyTorch streaming sequence layers

`aigpu_torch.sequence` binds the [selective scan](b2_kernels.md#selective-state-space-scan)
and [causal convolution](b2_kernels.md#streaming-causal-convolution)
through the explicit PyTorch [kernel session](b2_torch_kernels.md).
An unrolled graph can differentiate both a token stream and its
terminal state. Pass only a library for host execution. Add the
matching RV64 image for staged, synchronous native jobs. Keep the
session open until backward finishes.

## Packed sequences

`Mixer` packs a SiLU gate, the convolution inputs and per-head step
parameters in one input projection. A depthwise, causal filter with
SiLU acts on the input channels and grouped B and C coefficients.
The selective scan has a learned negative rate and skip per head.
A gated RMS normalization and a final linear projection return
features at the original width. Bias and any residual are suppressed
for inactive rows.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.qkv import Documents
from aigpu_torch.sequence import Boundaries, Layout, Mixer, Stream

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layout = Layout(width=8, channels=16, states=3, heads=4, groups=2)
    layer = Mixer(session, layout, stream=Stream(max_tokens=3))
    docs = Documents([[4, 2], [3]], time=7)
    x = torch.randn(*docs.shape, 8, requires_grad=True)
    controls = Boundaries.packed(docs)
    result = layer(x, boundaries=controls, final=True)
    assert result.output.shape == x.shape
    state = result.carry()
    assert state.nbytes == layout.geometry.nbytes(2)
    assert not result.output[1, 3:].any()
    result.output[0, 4:].sum().backward()
    assert not x.grad[0, :4].any()
```

Token tensors have shape [batch, time, channels]. An enabled reset
drops history before the step. A disabled step keeps all history
and emits zero, even if its reset bit is set. The two control matrices
must contain only zero and one. `Boundaries.packed` starts a new state
for every document. Pass `carry_first=True` when the first document
of each nonempty row continues from an earlier call. The position
origin used by rotary attention does not affect this recurrence.
An entirely padded row preserves its input state.

`Layout.from_config(config)` accepts a local Mamba-2 configuration
mapping with SiLU, expanded width equal to head count times head
width, and gated RMS normalization. Call `layer.import_weights(tensors,
prefix="backbone.layers.0.mixer.")` with a local mapping holding exactly
the mixer fields under this prefix. Shape and finite-value checks run
before copying into existing parameters. `export_weights` returns
independent CPU tensors. This conversion covers one mixer. Embeddings,
block normalization, residual policy and the vocabulary head belong to
the caller. Streaming and replay controls are execution choices. Load
the model parameters only into a compatible layer layout.

## Chunking and explicit history

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.sequence import Causal, Filter, Stream

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    op = Causal(groups=4, dilation=2, activation="silu")
    layer = Filter(session, 4, 3, spec=op, stream=Stream(3))
    data = torch.randn(2, 9, 4, requires_grad=True)
    plan = layer.estimate(data, final=True)
    assert plan.calls == 3
    start = layer(data[:, :5], final=True)
    end = layer(data[:, 5:], initial=start.carry(), final=True)
    combined = torch.cat([start.output, end.output], dim=1)
    torch.testing.assert_close(combined, layer(data).output)
    end.carry().square().mean().backward()
    assert data.grad is not None
```

The functional `Causal` operator uses filter shape [out, in/groups,
width]. The input gate multiplies each new drive before it enters
history. Optional output gating follows the filter activation. A
width-one filter has no history. `Filter.from_conv` accepts a plain
unpadded stride-one PyTorch Conv1d and reuses its parameters with
`share=True`. Inputs remain channels-last and the layer supplies
left padding from the state.

The functional `Scan` operator accepts the activation, the per-head
duration input, rate, B and C, then optional skip, bias, gate and
initial state. B and C can each be fixed [channels, states] or dynamic
[batch, time, groups, states]. `Dynamics` owns learned rate, duration
bias, skip and any fixed coefficient parameters. The default update
scales the input by the duration. `exact_hold=True` uses the integral
of the diagonal transition. `checkpoint="auto"` chooses a short
replay interval when it saves derivative tape. Request `final=True`
on either operator to keep the terminal state for the next caller.

`Stream` plans each distinct shape, including the last partial window.
It checks both forward and backward staging and device budgets for
the recurrent operator and shrinks the time width geometrically if
needed. Disable adaptation to enforce a fixed maximum width. The
budget is per native call. It excludes framework tensors, accumulated
gradients and retained activations. The input and output projections
and normalization of `Mixer` still process the complete submitted
sequence. Split the outer call with explicit state to limit those too.

Activation outputs follow the input dtype. History and scan state
cross window boundaries as FP32. An unsplit native operation can keep
FP64 intermediates longer and yield slightly different values. Shared
half-precision parameters are widened before receiving the sum of
window derivatives. To truncate the backward pass use `Stream(detach=True)`
for internal boundaries or `state.detach()` between calls. Either
operation preserves the values of both recurrent stores.

`State.select` compacts or duplicates batch rows with differentiable
gather. `chunks` returns views and `State.join` concatenates compatible
batches. `snapshot` copies and detaches both tensors. An optional
`max_bytes` bounds the resulting state payload. The caller owns beam
identity, model version, and any storage of snapshots beyond a step.

## Reproduce

Follow the [kernel setup](b2_torch_kernels.md#reproduce) with a current
combined operator image. Include `tests/python/aigpu_torch` in
`PYTHONPATH`. The offline Transformers comparison uses random tiny
layers with Transformers 4.57.6. It needs no external checkpoint.

```sh
make -j1 -C tests/libs/aigpu_operators ssm-host causal-host native
python -W error -m unittest -v test_sequence
python "$SRC/tests/python/aigpu_torch/sequence_transformers.py"
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank VORTEX_CP_POLL_TIMEOUT_S=240 \
  python "$SRC/tests/python/aigpu_torch/sequence_roundtrip.py"
```
