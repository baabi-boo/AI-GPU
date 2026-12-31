# Recurrent transducer training

The [native transducer kernel](b2_kernels.md#recurrent-neural-transducer-objective)
has separate direct and fused entry paths. Both use the
[training session](b2_torch_kernels.md) and the same
[transcript storage](b2_torch_ctc.md) as CTC. A blank advances by
one frame. Each nonblank advances the transcript by one token.
Repeated labels can share a frame, and the final blank consumes the
last frame. Predictor position zero denotes the start of the sequence.

## Training from supplied scores

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech import Transcript
from aigpu_torch.speech.transducer import Transducer

targets = Transcript.rows([[1, 1], [2]])
lengths = torch.tensor([1, 4])
scores = torch.randn(2, 4, 3, 5, requires_grad=True)
spec = Transducer(delay=.2, reduction="none")
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    edges = spec(session, scores, targets, lengths, posterior=True)
    edges.loss.mean().backward()
    torch.testing.assert_close(edges.blank.sum((1, 2)), lengths.float())
    torch.testing.assert_close(edges.label.sum((1, 2)), targets.lengths.float())
    assert edges.emission_times()[0].tolist() == [0., 0.]
    assert scores.grad[0, 1:].count_nonzero().item() == 0
```

Inputs have shape `[batch, time, target_capacity + 1, classes]`.
`kind="logits"` uses scaling, optional class bias, optional tanh
capping and log-softmax in that order. Supplied `log_probs` give the
independent score derivative. Use `projected` for the log-softmax
tangent, which adds the class probability times the posterior visit
probability. All modes consume finite data. A nonnegative `delay`
subtracts a cost proportional to the emission frame, normalized by
`max(1, length - 1)`. The optional half-open windows apply to label
emissions on the time axis.

Select `posterior=True` to receive two detached FP32 edge arrays.
Each cell carries the probability of taking its blank or its label
edge conditional on the transcript. Summing them gives visits.
Class bias, delay and windows affect these probabilities. Sequence
weights and loss reduction do not. `emission_times` uses -1 for an
unvisited label and `emission_windows` reports a central interval or
an empty range. Intervals come from separate marginals and need not
contain a common path with the requested joint probability.

## Fuse a joint network with the objective

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech import Transcript
from aigpu_torch.speech.transducer import Joiner, Transducer

x = torch.randn(2, 6, 8, requires_grad=True)
y = torch.randn(2, 4, 8, requires_grad=True)
target = Transcript.rows([[1, 2, 3], [3, 3]])
with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    module = Joiner(session, 8, 5, activation="silu", joint_bias=True,
                    spec=Transducer(cap=4., stride=2))
    expected = module.estimate(x, y, target)
    module(x, y, target).backward()
    assert session.calls()[-1].footprint == expected
    assert all(t.grad is not None for t in (x, y, *module.parameters()))
```

The joint path adds frame and predictor features and an optional
hidden bias, applies linear, tanh, ReLU or SiLU activation, then
projects to classes. The kernel evaluates scores at individual
lattice sites. No full four-dimensional logits tensor is passed or
retained. The learnable module owns projection and bias parameters.
Use `Transducer.joint` to supply independent tensors instead.

The default replay stride minimizes `ceil(T/k) + max(k,2)`
forward rows. Both directions recompute their required scores.
The underlying session measures inputs, published outputs and
workspace. `estimate` and `estimate_joint` use the requested
derivatives by default. Supply `gradients=()` to measure only the
forward. Optional posteriors add two FP32 arrays to the forward.
Only first derivatives are supported.

The [tests](../../tests/python/aigpu_torch/test_transducer.py)
exercise repeated labels, forbidden emission intervals, padding,
all direct conventions, delay derivatives, extreme projection
offsets and budget limits. Run
[transducer_roundtrip.py](../../tests/python/aigpu_torch/transducer_roundtrip.py)
with the plugin and matched native files for an exhaustive path
comparison including all six joint gradients on the host and RV64.
