# Native triplet ranking

`aigpu_torch.retrieval.triplet.Triplet` ranks embeddings with a hinge
or a temperature-scaled softplus. It accepts one embedding table and
either explicit three-column row indices or labels for native mining.
The report records the indices selected during forward. The pullback
recomputes the selection under PyTorch version checks, with no gradient
through discrete choices. It uses a sparse incidence list to combine
contributions to a shared input. See the
[C17 contract](../../sw/libs/aigpu_dnn/triplet/native.h).

Mining finds the farthest other same-class positive, then a negative
with a different label. When groups are supplied, positives from
the anchor's group are excluded. Hard mining uses the
nearest negative. Semi-hard mining requires a negative farther than
the positive, falling back to the farthest negative for `semi` and
disabling the triple for `semi_only`. Swap uses the nearer of the
anchor and positive as the negative's comparison point. Lower indices
break ties. A missing triple contributes zero. Strict mode rejects
ordinary anchors with no valid choice.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval import labels
from aigpu_torch.retrieval.triplet import Triplet

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    x = torch.randn(6, 5, requires_grad=True)
    ids = labels(torch.tensor([0, 1, 0, 1, -1, -100]))
    margin = torch.tensor(.5, requires_grad=True)
    policy = Triplet("semi", "euclidean", temperature=.1, swap=True)
    selection = policy(session, x, margin, labels=ids, report=True)
    triples = selection.tuples()
    replay = policy.explicit()(session, x, margin, tuples=triples)
    torch.testing.assert_close(selection.loss, replay)
    selection.loss.backward()
    assert selection.summary()["selected"] == 4
```

A diagnostic selection has eight columns with zero-based row indices,
a swap flag, distances, unweighted loss and an active flag. A missing
triple has three negative indices. `tuples()` maps these to the disabled
wire format. Compact export drops them entirely, so compact any per-item
weight and margin tensors with the same validity mask. A zero-item batch
cannot be submitted. Reduction `mean` counts available triples and
`active_mean` counts positive hinge gaps or every available softplus
item. The fixed zero slope also applies at distance and absolute-value
knots. The parameter `epsilon` enables per-row normalization when positive.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval.triplet import TripletLoss, Triplet

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    layer = TripletLoss(session, spec=Triplet(distance="manhattan"), margin=.5)
    anchor = torch.randn(4, 8, requires_grad=True)
    result = layer.aligned(anchor, torch.randn(4, 8), torch.randn(4, 8))
    result.backward()
    assert torch.isfinite(anchor.grad).all()
```

Use the [native training setup](b2_torch_kernels.md) with a triplet-capable
pair. Run `test_triplet` for the host controls, including an exact Euclidean
hinge equality. `triplet_roundtrip.py` compares native selection and all
four derivatives with exhaustive dense mining and PyTorch autograd on the
host and RV64 SimX. These small cases do not measure model quality.
