# Hard and soft time alignment

`aigpu_torch.retrieval.alignment.TimeWarp` compares two batches of
sequences in batch, time, feature order. The operation takes an explicit
scalar temperature `gamma`. Positive values assign each path mass
proportional to the exponential of its negative cost divided by gamma.
The result is negative gamma times the log partition function and can
be negative even when every frame cost is nonnegative. Zero selects
the minimum-cost path with ties favoring the diagonal predecessor.
Use `hard` for discrete selection without a temperature derivative.

Path costs sum diagonal-weighted squared or absolute differences and
optional penalties for one-sided steps. Per-example weights apply to
the cost before reduction. Optional length normalization divides by
the sum of active lengths. A Boolean mask and diagonal radius can
restrict the allowed cells. Empty pairs have zero cost. One-sided
empty sequences and disconnected paths fail unless `zero_infinity` is
set. The mean always divides by the full batch count.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval.alignment import TimeWarp

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    left = torch.rand(2, 4, 3, requires_grad=True)
    right = torch.rand(2, 5, 3, requires_grad=True)
    gamma = torch.tensor(.5, requires_grad=True)
    compare = TimeWarp(radius=2, normalize=True)
    options = dict(left_lengths=torch.tensor([4, 3]), right_lengths=torch.tensor([5, 2]))
    out = compare(session, left, right, gamma, report=True, **options)
    out.loss.backward()
    assert gamma.grad <= 0 and not out.visits.requires_grad
    assert out.visits[1, 3].count_nonzero() == 0
    assert right.grad[1, 2:].count_nonzero() == 0
```

Reported visit counts are detached and unscaled. A row sum is the
expected number of times that frame participates. `centers` averages
the opposite frame index over visits. `transfer` applies the same
weights to another set of features with gradients only for those
values. Use `reverse=True` to exchange the two axes. The helper
`paths` accepts only discrete connected paths. It rejects fractional
occupancies. When the alignment is absent it returns an empty tuple.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval.alignment import TimeWarp

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    a = torch.tensor([[[0.], [1.]]])
    b = torch.tensor([[[0.], [0.], [1.]]])
    policy = TimeWarp()
    result = policy.hard(session, a, b, report=True)
    assert result.paths()[0] == ((0, 0), (0, 1), (1, 2))
    torch.testing.assert_close(result.transfer(b), a)
    gamma = torch.tensor(.2)
    assert policy.divergence(session, a, a, gamma).item() == 0.
```

`divergence` subtracts half of each self-cost from the cross-cost. It
preflights all three comparisons and their requested pullbacks, using
shared FP32 input casts and an FP64 final subtraction. It is restricted
to unconstrained paths without a length divisor or zero-infinity fallback.
It does not clip rounding residuals.

The cell budget bounds the padded lattice even when a mask is sparse.
The session enforces transfer, staging and workspace byte budgets for
each native invocation. Additional PyTorch operations such as computing
FP64 weights consume memory outside those limits. Run `test_alignment`
with the [training library setup](b2_torch_kernels.md). The independent
`alignment_roundtrip.py` comparator enumerates every path on small
masked examples and checks the loss, occupancies and six floating
derivatives against the C++ host path and RV64 SimX.
