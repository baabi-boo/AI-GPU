# Native PyTorch optimizer updates

Use the [kernel environment](b2_torch_kernels.md#reproduce) with the
combined C library and an optional matching RV64 module. Session
selection and memory limits apply to the entire update. One call to
`Optimizer.step` combines all parameters with gradients across active
parameter groups. PyTorch retains ownership of the live parameters.
The library receives private FP32 planes, one range per active tensor
and one global clipping policy.

```python
import os
import torch
from aigpu_torch import nn
from aigpu_torch.kernels import Session
from aigpu_torch.optim import Clipping, DynamicScale, Optimizer

torch.manual_seed(391)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    model = nn.Linear(session, 5, 3)
    loss_fn = nn.CrossEntropyLoss(session)
    optimizer = Optimizer(session, model.parameters(), algorithm="adamw",
                          lr=.05, clipping=Clipping(max_norm=1.),
                          dynamic_scale=DynamicScale(initial=32., interval=3))
    x = torch.randn(8, 5)
    y = torch.arange(8) % 3
    for _ in range(6):
        optimizer.zero_grad(set_to_none=True)
        loss = loss_fn(model(x), y)
        optimizer.scale(loss).backward()
        memory = optimizer.estimate()
        optimizer.step()
        assert optimizer.last_report.footprint == memory
        assert not optimizer.last_report.skipped
    assert optimizer.get_scale() == 128.
```

For a mixed plan, pass ordinary PyTorch parameter group dictionaries.
The `algorithm` key can select a different update for each group.
Defaults common to all active groups are `lr=0.001`, `weight_decay=0`
and `maximize=False`. Use algorithm-specific keywords only for groups
that implement them.

| Algorithm | Group options | FP32 state |
|---|---|---|
| `sgd` | `momentum`, `dampening`, `nesterov` | Optional velocity |
| `adam` and `adamw` | `betas`, `eps`, `amsgrad` | Two moments and optional maximum |
| `lion` | `betas` | Momentum |
| `adagrad` | `lr_decay`, `eps` | Sum of squared gradients |
| `rmsprop` | `alpha`, `eps`, `momentum`, `centered` | Second moment, optional velocity and mean |
| `hold` | No update | Previous state retained |

An absent gradient also suspends a parameter, including weight decay
and the step counter. Use `reset_state(group=i)` before changing a
populated group's optimizer algorithm or state layout. Repeated
parameters, overlapping writes and possible overlap with gradients are
rejected before execution. Strided storage is checked conservatively by
address bounds, so interleaved disjoint views sharing an address range
can also be rejected. The total active length must fit uint32.

## Precision and recovery

Use a single scale across all backward calls accumulated before a
step. Call `optimizer.scale(loss)` with a dynamic policy. Alternatively,
for manually scaled gradients use `step(loss_scale=value)` without
dynamic scaling. Use only one scaling mechanism. Unscaling, optional
value clipping, global norm clipping and the actual update happen in
the selected backend. The default scale is one. An infinite, NaN or
out-of-FP32-range unscaled gradient causes a kernel error unless
`skip_nonfinite=True`, which is automatic for dynamic scaling. In skip
mode the step preserves parameters, state and counters and backs off
a dynamic scale. The gradient buffers remain unchanged, including
nonfinite values. Clear them before the next attempt.

`last_report` includes the norm, overflow and clamp counts, the clip
factor, scale transition and first invalid flat offset and group/index
pair. It is `None` when there are no updates or an exception prevents
completion. Native failures occur before any model copy. The wrapper
also checks that all candidate updates fit their destination dtypes
before copying. An ordinary copy failure attempts rollback from saved
values. Rollback cannot undo PyTorch version increments. Do not mutate
weights, gradients, state or parameter groups concurrently.

FP16 and BF16 parameters retain an FP32 master copy. If weights have
been intentionally replaced, use `refresh_masters()` to adopt their
values while retaining moments or reset the corresponding state.
Save the model and optimizer state dictionaries together. Restore the
model first. The optimizer validates group lengths, accumulator shapes,
state types and rounded master values, and restores its private state
in CPU FP32. Keep parameter order and dtypes stable. Callers using
named groups should preserve their names. Never serialize an active
session.

## Reproduce the comparison

```sh
python -B -m unittest -v test_kernel_optimizer
python -B "$SRC/tests/python/aigpu_torch/optimizer_roundtrip.py"
```

The standalone trial compares AdamW, Nesterov SGD and centered
RMSProp against independent PyTorch optimizers in the same clipping
domain. The third step injects an infinity. It checks that every
parameter and accumulator remains unchanged and that the fourth step
resumes at the lower scale. The same test runs on the host and on
RV64 SimX. The host suite also covers AdaGrad, Adam, Lion, half
precision masters, learning-rate scheduling, rollback and state reload.
