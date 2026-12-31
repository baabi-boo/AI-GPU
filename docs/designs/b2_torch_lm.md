# Chunked language-model training in PyTorch

The B2 vocabulary [kernel](b2_kernels.md) projects hidden states and
computes sparse cross entropy in one operation. It retains a bounded
number of partial distributions for each token. The backward pass
recomputes scores in blocks of vocabulary classes. Training therefore
needs no full matrix of token scores unless the caller requests a copy.

## Tied weights and monitoring

```python
import os
import torch
from aigpu_torch.embedding import Embedding
from aigpu_torch.kernels import CrossEntropy, Session
from aigpu_torch.lm import Head, Meter, Objective, Partition
from aigpu_torch.qkv import Documents

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    docs = Documents([[2, 3], [4]])
    ids = docs.assemble([torch.tensor(t) for t in ([4, 1], [3, 7, 2], [2, 9, 1, 8])])
    table = Embedding(session, 32, 8)
    objective = Objective(CrossEntropy(smoothing=.05, z_loss=.001), chunk=7)
    head = Head.from_embedding(session, table, objective=objective,
                               partition=Partition(max_tokens=4))
    labels = docs.labels(ids)
    hidden = table(ids)
    plan = head.estimate(hidden, labels)
    assert plan.calls == 3
    batch = head.classify(hidden, labels, prediction=True)
    assert batch.logits is None and batch.summary.loss.active == 6
    meter = Meter()
    meter.update(batch.summary)
    print(meter.summary.accuracy, meter.summary.perplexity)
    batch.loss.backward()
    assert table.weight.grad is head.weight.grad
```

The example uses the embeddings directly as hidden states. A decoder can
apply [self-attention](b2_torch_qkv.md) and feed-forward layers between
the two calls.

* `Head.from_embedding` shares the actual parameter. Use dense table
  gradients and disable mutable norm clipping. A gradient from the
  vocabulary head can touch every row, including an input padding row.
  Construct ties before building an optimizer and rebuild them before
  loading a model checkpoint. `from_linear` reuses parameters of a plain
  PyTorch projection. It does not migrate module hooks.
* `head(input, labels)` returns FP32 loss. `head(input)` and `project`
  explicitly return a differentiable dense score tensor. Both score
  paths apply projection scale before bias and the optional tanh cap
  after bias. The two kernels can round their accumulations differently.
  `next_token` shifts labels and sample weights by one within a dense
  sequence. For packed sequences use prealigned `Documents.labels`.
* `linear_cross_entropy` is the one-call functional entry point.
  `Objective` stores a [cross-entropy configuration](b2_torch_kernels.md)
  and a class chunk size. Only input, weight and optional bias support
  gradients. Labels use int32 or int64. The binding checks them before
  narrowing, including the ignore index. All tensors share one CPU or
  logical AIGPU device. Keep the native session live through backward.
* `classify` additionally returns a double-precision summary and can
  request detached CPU tensors with `logits=True`, `prediction=True`
  or `log_partition=True`. These include ignored rows. Integer
  predictions are uint32 and use the lowest class in a tie.
  Diagnostics are omitted from the pullback.
* `none` yields weighted losses per token. `sum` adds the numerators.
  The three means divide by the number of active tokens, the active
  sample weight sum, or the active sum of sample weight times the hard
  label's class weight (`mean`, `sample_mean`, `label_mean` respectively).
  Hard targets default to `label_mean`. Zero denominators yield zero
  loss and zero gradients. Smoothing occurs before class weighting.
* `Meter` merges the raw loss terms and denominators of batches with a
  common objective. It exposes accuracy, bits per token and perplexity
  over unweighted hard labels even with smoothing, z penalty and class
  weights. Empty accuracy and perplexity are `None`. Perplexity also
  returns `None` if exponentiation would overflow. Use `mean_nll` for
  the log value. Its state dictionary contains no tensors.

## Staging and vocabulary blocks

`Objective.estimate` checks both passes without launching a kernel.
It accounts for the requested gradients and reports the footprint of a
dense score matrix for comparison. Chunk zero uses the native default,
up to 256 classes. Choosing a smaller chunk can also increase temporary
space for partial distributions.

`Partition` optionally splits the leading token axes. A caller-selected
vocabulary chunk is fixed. In automatic mode the planner probes the
default and requested candidate widths. For each, it finds the largest
token tile admitted by the session, verifies the irregular tail, then
ranks feasible choices by call count, vocabulary blocks and peak bytes.
This does not benchmark throughput. Excluding full diagnostics, the
number of admitted tokens controls the size of temporary row arrays.
Weight and weight-gradient matrices still have to fit one call.

For a normalized loss each tile emits an FP32 sum and the host combines
those sums in FP64 before dividing by one global denominator. Every
partial sum must fit FP32. A partitioned result can differ slightly from
a single-call mean. Shared weight and bias derivatives accumulate in
FP32 before one conversion to their leaf dtype. The budget covers
native per-call storage. It
excludes framework tensors, widened parameters, the autograd graph, flattened copies of
strided inputs, concatenated diagnostics and the Python process.

## Completion scores and pairwise loss

```python
import os
import torch
from aigpu_torch.kernels import Session
from aigpu_torch.lm import Head, Pairs, Preference, continuation_labels, score
from aigpu_torch.qkv import Documents

with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
    docs = Documents([[4, 3]])
    tokens = torch.tensor([[2, 3, 4, 1, 2, 3, 8]])
    target = continuation_labels(tokens, docs, [2, 2])
    head = Head(session, 8, 16)
    x = torch.randn(1, 7, 8, requires_grad=True)
    policy = score(head, x, target, documents=docs, require_tokens=True)
    assert policy.count.tolist() == [2, 1]
    fixed = policy.detached()
    comparison = Preference(beta=.2).compare(policy, Pairs([0], [1]), fixed)
    comparison.loss.backward()
    print(comparison.loss.item())
```

In training, supply detached reference scores from a fixed model on the
same selected completions. The example uses the initial policy as its
own reference. `score` uses unsmoothed aligned hard-label likelihoods
with the head's scale and cap. A prompt length P starts scoring the
target at P from activation P−1. Supply a beginning token to include
the first content token. Each comparison needs two distinct documents
with at least one selected target each. The preference loss supports
sigmoid with optional smoothing, hinge and IPO, explicit length
normalization, fixed pair weights and a reference-free mode. Pairwise
reductions use PyTorch tensor operations after the B2 score calls.

## Reproduce

Use the [kernel setup](b2_torch_kernels.md#reproduce) and a matching
module and shared library from the configured RV64 tile build.
Include `tests/python/aigpu_torch` in `PYTHONPATH`.

```sh
make -j1 -C tests/libs/aigpu_operators lm-host native
python -W error -m unittest -v test_kernel_lm test_lm_scores
VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
  python "$SRC/tests/python/aigpu_torch/lm_roundtrip.py"
```

The last comparison performs two updates on both the host kernel
library and RV64 SimX with a class chunk of two, including an uneven
tail. The weighted and capped dense reference uses PyTorch operations.
These are functional results. No hardware throughput is inferred.
