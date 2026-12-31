# Preparing PyTorch models for B2

Use `aigpu_torch.models` to inspect a local module and adapt selected leaves
to native kernels. This path works with CPU tensors for host comparisons
and with the [aigpu device](b2_torch.md). It needs an explicit native
[session](b2_torch_kernels.md). Calling `prepare` does not install global
ATen handlers. The separate [eager dispatcher](b2_torch_dispatch.md) can
route standard calls that remain in a model.

## Inspect and run a classifier

```python
import os
import torch
from torch import nn
import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.models import Policy, inspect_model, prepare

aigpu_torch.register()
network = nn.Sequential(
    nn.Conv2d(3, 8, 3, padding=1),
    nn.BatchNorm2d(8),
    nn.SiLU(),
    nn.AdaptiveAvgPool2d(1),
    nn.Flatten(),
    nn.Linear(8, 4),
)
policy = Policy(convolution="indexed")
plan = inspect_model(network, policy)
assert plan.retained[0].paths == ("4",)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    prepared = prepare(session, network, policy=policy, device="aigpu")
    x = torch.randn(3, 3, 8, 8).to("aigpu")
    scores = prepared.model(x)
    scores.square().mean().backward()
    assert session.stats()["pullbacks"] == 5
    network.load_state_dict(prepared.model.state_dict(), strict=True)
    assert network[1].num_batches_tracked.item() == 1
```

Supply a paired `kernel.vxbin` as the second argument to `Session` to
execute the selected leaves on RV64. Keep the session alive through
backward. Use `aigpu_torch.nn.bind` to rebind the adapted tree between
iterations. Existing graphs retain their original session.

`inspect_model` counts the elements of distinct parameters and buffers.
The JSON-compatible `plan.as_record()` lists each leaf once and all its
paths. Local counts can include a parameter tied across several leaves.
The report covers selection. `prepare` also validates layer options and
registered state. Tensor shapes, finite values and per-call budgets remain
runtime checks.

## Keep optimizer history

```python
import os
import torch
from torch import nn
from aigpu_torch.kernels import Session
from aigpu_torch.models import Policy, prepare

model = nn.Sequential(nn.Linear(6, 8), nn.GELU(), nn.Linear(8, 2))
optimizer = torch.optim.AdamW(model.parameters(), lr=0.001)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    policy = Policy(families=["linear"], exclude=["2"])
    training = prepare(session, model, policy=policy, share=True).model
    assert training[0].weight is model[0].weight
    optimizer.zero_grad()
    training(torch.randn(4, 6)).square().mean().backward()
    optimizer.step()
    assert len(optimizer.state) == 4
```

The default copies registered parameters and buffers, clears old gradients
on the copies and preserves object ties. `device` places those copies on
one device in the same pass. Moving a module later with `Module.to` can
replace parameter objects. Build a new optimizer after moving. With
`share=True` the returned modules refer to the same state as the original
tree, including gradients and running statistics. Leave `device` unset
and serialize training updates when sharing. Each tree has independent
training flags.

## Selection and limitations

| Family | Plain PyTorch leaves |
|---|---|
| `convolution` | Conv and ConvTranspose in one to three dimensions with `direct`, `indexed` or `lowered` scheduling |
| `pool` | Average, maximum and adaptive pooling in one to three dimensions. `indexed_pool` applies to fixed windows |
| `channel` | [BatchNorm, InstanceNorm and GroupNorm](b2_torch_channel.md) |
| `linear` | Linear with optional bias |
| `layer_norm` | Single-axis LayerNorm or RMSNorm with explicit positive epsilon |
| `pointwise` | Out-of-place ReLU, LeakyReLU, Hardtanh, Hardswish, ELU, GELU, SiLU, Sigmoid, Tanh, Mish and default Softplus |
| `softmax` | Softmax and LogSoftmax with `dim=-1` |

The policy matches exact layer types. Other types and subclasses retain
their Python implementations. `exclude` lists exact paths to leave intact,
including their descendants. Excluding one of two names of the same
selected leaf raises an error. Calls to functional APIs in a custom
forward are outside this rewrite. Check that parent code uses the adapted
leaves through their forward interface. Custom attributes and behavior
that depend on concrete child classes can change.

Use trusted, initialized models with ordinary module deep-copy semantics.
Conversion can invoke Python code in the model. It rejects cycles,
previously bound native leaves, selected modules with hooks, and custom
forward overrides. Independent copies also reject tensor gradient hooks
and distinct state views sharing storage. Select shared state to retain
those tensors on their original device. Dtype, training population and
rank limits of each native family apply. Choose `state_dict` for checkpoint
exchange and recreate the session at load time.

## Local checks

With the plugin built and the session environment configured, run
`python -m unittest discover -s tests/python/aigpu_torch -p test_models.py -v`.
With Transformers 4.57.6 installed, this builds a small randomly initialized
ResNet classifier locally. It compares training and evaluation scores,
input and parameter gradients, and buffers under both dispatch and
adaptation. This comparison uses the host kernel library. It does not
download model weights.

`python tests/python/aigpu_torch/models_roundtrip.py` checks a smaller
convolution, batch normalization, SiLU and linear classifier on both host
and SimX against an FP64 PyTorch reference. The test compares gradients
and the batch counter as well as logits and running mean and variance.
