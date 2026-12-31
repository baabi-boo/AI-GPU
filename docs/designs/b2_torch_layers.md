# Trainable B2 modules

`aigpu_torch.nn` builds ordinary PyTorch modules around the explicit
[B2 native kernel session](b2_torch_kernels.md). The modules can be
combined with ordinary PyTorch layers, optimizers and state dictionaries.
Create a fresh session for each process and keep it live through backward.

## Fit a low-rank adapter

With the [native environment](b2_torch_kernels.md#reproduce) configured,
this example trains two small matrices while leaving a base projection
unchanged. The session selects the host C implementation. Pass the
matching RV64 module as its second argument to simulate the kernel calls.

```python
import os
import torch
from aigpu_torch import nn
from aigpu_torch.kernels import Session

torch.manual_seed(71)
x = torch.randn(16, 5)
target = (x[:, 0] > 0).long()
base = torch.nn.Linear(5, 2)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as backend:
    layer = nn.Linear.from_linear(backend, base, rank=2, freeze_base=True)
    criterion = nn.CrossEntropyLoss(backend)
    optimizer = torch.optim.AdamW(layer.parameters(), lr=.1)
    history = []
    for _ in range(16):
        optimizer.zero_grad(set_to_none=True)
        loss = criterion(layer(x), target)
        loss.backward()
        optimizer.step()
        history.append(loss.item())
    assert history[-1] < history[0]
    assert layer.weight.grad is None
    torch.testing.assert_close(layer.weight, base.weight)
    merged = layer.export_linear()
    torch.testing.assert_close(merged(x), layer(x), atol=1e-5, rtol=1e-5)
```

`Linear` uses a matrix in output-by-input order. It supports a low-rank
update with two trainable projections and a default multiplier of
`1 / rank`. The up matrix starts at zero. The adapter starts with no
effect on the output. `from_linear` copies weights and bias by default.
Pass `share=True` to reuse the original parameters. `export_linear`
merges the adapter into an independent PyTorch projection. It rejects
a fused activation.

## Transformer layers

`GroupedAttention` takes batch-major input and optional cross-attention
context. The model width, KV width, key feature dimension, value dimension
and number of heads can be chosen separately. The rotary table is a
nonpersistent buffer. For sliding causal attention, `window` is the
number of tokens including the current one. With dropout enabled,
`sample_keep` draws a training mask on the projection device. A supplied
keep mask replays a decision. Evaluation disables dropout.
`with_statistics` also returns [attention losses](b2_torch_attention.md).

`TransformerBlock` composes this operation with two pre-normalizations,
two residuals and a dense gated MLP or trainable routed `Mixture`.
The `enabled` argument controls expert admission only. Use separate
attention visibility and loss masks. For corrected-pair routing, call
`Mixture.update_correction` after backward to adjust group selection
from the detached admission counts. A supplied logits tensor bypasses
the router projection and receives its own derivative.

`CrossEntropyLoss` always treats the last axis as classes. With
`shift=True` it uses logits at positions before the last one to predict
the following labels. Sample weights follow the label, including the
shift. Pass -100 to ignore an index by default. Normalized dense targets
are also supported.

## State, execution and tests

Sessions are external resources. Save `state_dict()` and construct the
same model with a new session before loading it. `nn.sessions(model)`
lists bound sessions. `nn.bind(model, session)` retargets subsequent
forwards, leaving outstanding backward graphs attached to their original
session. Avoid rebinding during an active forward.

The native projection and loss operators compute the updates' forward
and backward values. Ordinary PyTorch optimizers on the logical device
use the host ATen path. The examples measure numerical agreement and
convergence only. Under the kernel environment, run

```sh
python -B -m unittest -v test_kernel_modules
python -B "$SRC/tests/python/aigpu_torch/module_train.py"
```

The second command compares three low-rank SGD steps with a PyTorch
reference in both host and RV64 sessions. It checks losses, each
adapter's gradient, a frozen base and a merged projection.
