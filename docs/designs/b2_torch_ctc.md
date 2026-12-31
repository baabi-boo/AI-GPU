# Training acoustic models with CTC

The [CTC library](b2_kernels.md#connectionist-temporal-classification)
consumes a tensor of shape `[batch, time, classes]`. The PyTorch
adapter uses the same [session](b2_torch_kernels.md) as the other
native objectives. Select the matching host library or provide both
library and RV64 module for device execution. A failed native request
propagates to the caller. No host retry occurs.

## Padded and concatenated transcripts

`Transcript.rows` takes a list of nonblank class sequences, including
empty sequences. `padded` accepts an integer matrix with optional row
lengths. `concatenated` accepts a contiguous logical stream of tokens
and the length of each example. Both constructors may take matching
`first` and `stop` tensors limiting the frames occupied by each token
to a half-open interval. They copy active labels and clear ignored
padding, including negative padding sentinels. Their default padded
capacity limit is 16,777,216 slots, charging at least one slot per
row even for an empty transcript. Metadata may use int32, int64 or
uint32. All wire values must be representable as unsigned 32-bit
integers. A direct `Transcript` construction borrows tensors and
requires representable padding too.

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech import CTC, Transcript

t = Transcript.concatenated(torch.tensor([2, 2, 1]), torch.tensor([2, 1]),
                            first=torch.tensor([0, 2, 1]), stop=torch.tensor([2, 5, 3]))
assert t.minimum_frames().tolist() == [3, 2]
x = torch.randn(2, 6, 4, requires_grad=True)
bias = torch.zeros(4, requires_grad=True)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    loss, occupancy = CTC(cap=3.).occupancy(session, x, t, torch.tensor([5, 3]), bias=bias)
    loss.backward()
    torch.testing.assert_close(occupancy.sum(2), torch.tensor([[1., 1., 1., 1., 1., 0.],
                                                               [1., 1., 1., 0., 0., 0.]]))
    assert not occupancy.requires_grad and bias.grad is not None
```

Repeated adjacent tokens require a blank between them. The earliest
completion calculation reports -1 when valid timing windows conflict.
The kernel separately checks window bounds against each input length.
Use `zero_infinity=True` to give impossible paths zero objective,
posterior and derivatives. Otherwise an impossible path fails the batch.
Malformed labels or windows always fail.

## Objective conventions

FP16, BF16 and FP32 inputs stage through contiguous FP32 copies. Loss
and detached frame occupancy use FP32. Input gradients return at their
original precision. Only first derivatives are supported.

* `kind="logits"` applies positive scale and optional class bias, then
  optional tanh capping and log-softmax. Trainable sequence weights
  multiply losses before reduction. Occupancy remains unweighted.
* `kind="log_probs"` treats each supplied score as independent. The
  score gradient of an unreduced unweighted row is negative occupancy.
* `kind="projected"` adds the exponential of each active score to
  that derivative in the log-softmax tangent space. The `CTCLoss`
  module and `ctc_loss` use this convention with PyTorch time-major
  or unbatched inputs. Both take an explicit session first. Supply
  finite nonpositive log probabilities and tensor lengths.

The default mean divides each row by its target length, clamped to at
least one, before averaging. Use `batch_mean` for a direct average,
`sum` for a total or `none` to retain one value per example.

## Grouping by input length

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech import Batching, CTC, Transcript

scores = torch.randn(4, 12, 5, requires_grad=True)
lengths = torch.tensor([2, 12, 4, 9])
target = Transcript.rows([[1], [1, 2, 3], [], [3, 3]])
policy = Batching(max_batch=2, max_frames=24, max_cells=200)
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    args = session, CTC(), scores, target, lengths
    costs = policy.estimate(*args)
    assert costs.calls == 4 and costs.partition.frames == 32
    policy.loss(*args).backward()
    assert scores.grad[0, 2:].count_nonzero().item() == 0
    assert session.stats()["peak_staging"] == costs.peak_staging
```

The planner chooses contiguous groups in a stable order by frames,
targets, work, or input order. For that order it minimizes call count,
then padded score elements plus expanded lattice cells. Each group
reserves at least one frame. Time is bounded by batch size times the
configured group limit, plus sorting. It stores one predecessor per row.
The logical lattice budget includes all frame and blank-interleaved
target combinations. Actual checkpoint memory depends on the stride.

For `T` frames, the default stride `k` minimizes
`ceil(T/k) + max(2,k-1)` forward rows and prefers shorter replay on
ties. A specified stride is clipped to each group's physical time.
All groups undergo native admission before gathering their scores.
The reported peak covers session resources per call. Caller tensors,
PyTorch gathers, autograd state and the optional assembled posterior
require separate storage. Admission checks shapes and resource needs.
The kernel checks values when each group runs. A later error can
therefore leave earlier completed calls in session history.

Grouping reorders rows internally, restores the original order and
performs the full reduction in FP64 in PyTorch. Per-row weighted
losses must fit FP32 even if their average would fit. An oversized
final reduction raises `OverflowError`. Shared bias gradients
accumulate in FP32. Ordering and rounding may differ from a single
batch. The [tests](../../tests/python/aigpu_torch/test_ctc.py) compare
path enumeration, gradients, window boundaries, planner optimality
and actual allocation records. Run
[ctc_roundtrip.py](../../tests/python/aigpu_torch/ctc_roundtrip.py) with
the dispatch plugin and both session paths to check host and RV64.
