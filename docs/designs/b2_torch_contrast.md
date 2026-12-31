# Native contrastive training and retrieval

The `aigpu_torch.retrieval` objective consumes two banks of embeddings
with the same width. It streams pair scores through the native reduction
and recomputes scores during the pullback. Scratch includes row partitions
and selected gradient accumulators. A user-configurable pair limit bounds
the logical matrix size independently of the session byte limits.

## IDs and directions

Omit IDs to match the diagonal of equal-length banks. Otherwise give a
vector for each bank. Use matching ordinary IDs for positive pairs,
`NEGATIVE` for a distractor that cannot be an anchor and `DROP` for a
padded row. The helper `labels` maps signed class sentinels to these two
reserved uint32 values. Unmatched ordinary anchors contribute no loss by
default and still participate as negatives. Strict mode rejects them.

Each direction computes its own reduction over matched anchors, with
optional row weights. A margin lowers positive logits before normalization.
`positives="uniform"` trains every matched candidate. `positives="set"`
optimizes the total probability mass of the matched set. Label smoothing
mixes in a uniform target over valid candidates. Cosine uses a stabilizer
inside the square root of each squared norm. An optional diagonal metric
weights the numerator. Distance uses negative half squared distance.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval import Contrast, labels

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    query = torch.randn(3, 8, requires_grad=True)
    docs = torch.randn(5, 8, requires_grad=True)
    objective = Contrast(positives="set", smoothing=.03)
    ids = dict(left_ids=torch.tensor([0, 1, 2]),
               right_ids=labels(torch.tensor([0, 1, 1, 2, -1])))
    out = objective(session, query, docs, torch.tensor(8.), report=True, **ids)
    out.loss.backward()
    assert out.left.positives.tolist() == [1, 2, 1]
    assert out.right.summary()["matched"] == 4
    assert torch.isfinite(query.grad).all()
```

A requested report returns the training loss and detached row diagnostics.
The confidence and rank use the training logits, including margin and bias.
The highest-scoring candidate wins with ties broken by row number.
`recall(k)` counts a query as successful if any positive is among the first
k candidates. Means exclude unmatched rows and are zero for an empty set.

## Training with earlier examples

`PairedProjection` combines two native projections and a temperature loss.
It can tie weights or learn the diagonal metric. Use `MemoryBank` to
extend one direction with detached candidates. The bank and the loss
are modules with ordinary PyTorch state dictionaries. Store the capacity,
width, objective settings and projection layout with your checkpoint.
Updates must have a single writer. Insert candidates explicitly after an
accepted optimizer step. This keeps failed steps from changing the queue.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval import Contrast
from aigpu_torch.retrieval.training import MemoryBank, PairedProjection

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    model = PairedProjection(session, 4, 5, 3, learn_metric=True,
                             spec=Contrast(left_factor=1., right_factor=0.))
    optimizer = torch.optim.SGD(model.parameters(), lr=.001)
    memory = MemoryBank(8, 3)
    for _ in range(2):
        optimizer.zero_grad(set_to_none=True)
        left, right = model.encode(torch.randn(2, 4), torch.randn(2, 5))
        loss = memory(model.objective, left, right)
        loss.backward()
        optimizer.step()
        memory.push(right)
    assert memory.snapshot().size == 4
```

When no IDs are supplied, only the current aligned pairs match and all
past rows are distractors. With explicit IDs, retained ordinary IDs
can become additional positives. The storage budget bounds the bank and
each candidate batch separately. Temporary gathers and retained PyTorch
graphs consume additional memory. The tests cover wraparound and updates
before backward. The separate `contrast_roundtrip.py` compares both
directions, all eight gradients and detached statistics on host and RV64
SimX against a dense PyTorch calculation. Use the
[training environment](b2_torch_kernels.md) with a contrast-capable pair.
