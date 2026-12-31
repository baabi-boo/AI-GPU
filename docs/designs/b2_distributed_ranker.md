# Training and evaluating a sharded next-item ranker

Use `aigpu_ccl.ranker` to learn one item table from ordered sessions.
For every prefix the model ranks the next item by dot product with a
weighted history vector. The history and candidate encoders share
the same weights. Workers exchange row requests, query vectors,
candidates and sparse adjoints over local CCL sockets. Each worker
owns a slice of the item table and corresponding optimizer history.

The default Linux host workload uses NumPy arithmetic, the managed
software-board runtime and real AF_UNIX collectives. The optional
[owner scorer](b2_distributed_scorer.md) supports C++ and RV64 SimX
selection for hard negatives, holdout evaluation and new queries. The
corpus and optional shuffle index must fit on every participating host
process. The model and optimizer history stay sharded. Neither host
timings nor socket traffic estimate native accelerator performance.

## Reproduce

Set `SRC` and follow the [configured build](b2_distributed.md#build-and-check)
from a Linux application build directory.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
make -j1 -C sw/runtime_b2/drm_api
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONPATH="$SRC/sw/ccl/python:$SRC/sw/runtime_b2/python:$SRC/tests/ccl/managed:$PYTHONPATH"
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/ranker" -v
```

The following run trains on two workers, closes both boards, restores
under three new owners and finishes the same shuffled epoch. Each worker
evaluates its own holdout subset and makes a prediction for a new session.

```python
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
from tempfile import TemporaryDirectory

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import checkpoint, embedding, ranker, sparse
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
data = ranker.Sessions.from_sequences([
    [1, 0, 2, 1, 2],
    [2, 4, 3, 4, 3],
    [3, 0, 4, 1, 0],
], rows=5)
options = ranker.Options(ranker.Context(2, decay=.75), batch_size=5,
                         negatives=2, seed=18)


def member(session):
    with session, c.Group(session) as group, runtime.mock() as board:
        table = embedding.Table.balanced(data.rows, 8, group.size)
        trainer = ranker.Trainer(sparse.Optimizer(table), data, options)
        with board.open() as file, file.reserve() as lease:
            if group.size == 2:
                with trainer.initialize(group, lease, seed=9) as start:
                    with trainer.step(group, start.state, lease) as first:
                        assert first.observation.applied
                        trainer.save(group, first.state, vault, expected=0)
                        return first.mean
            with trainer.restore(group, lease, vault, updates=1) as restored:
                with trainer.step(group, restored.output, lease) as step:
                    assert step.counts.targets == 4
                    result = trainer.evaluate(group, step.state, cutoffs=(1, 3))
                    ids = np.array([group.rank, 2], dtype="u4")
                    offsets = np.array([0, 2], dtype="u4")
                    served = trainer.recommend(group, step.state, ids, offsets,
                                               k=2, explain=True)
                    return result.report[3].recall, served.explain(0, 0).by_item()


with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=3) as pool:
    vault = checkpoint.Vault.create(Path(tmp) / "run")
    initial = list(pool.map(member, c.Session.local(2, 101)))
    after = list(pool.map(member, c.Session.local(3, 102)))
    assert initial[0] == initial[1]
    assert len({item[0] for item in after}) == 1
    print(initial[0], after)
```

## Corpus and epoch order

A session is a sequence of item IDs in event order. Consecutive
occurrences are distinct. A session of length n with minimum history
m and holdout h contributes n − m − h training examples and h validation
examples. Zero training examples in a session are legal when the
full dataset contains at least one. Alternatively, construct `Sessions`
directly from flat integer item IDs and offsets with a terminal sentinel.
The immutable storage charge is four bytes per item, two 32-bit indices
per session and one additional offset. Corpus identity includes the
session boundaries, complete sequence, declared row count and split.

Only events strictly before the requested position enter a query.
For a validation event its prefix includes earlier validation events
of that session. This evaluates a stream in which actual clicks become
known one at a time. Holdout items never enter an optimizer step as
positive training labels. They remain possible negative candidates
because the item catalog is known.

`Schedule.window(updates, rank, size)` returns the next global window
and one contiguous source slice. Short final batches weight their
actual examples equally. The next epoch begins only when that batch
succeeds. With no seed the order follows the corpus. A seed selects
a deterministic order per epoch, obtained by stable sorting PCG64
keys with training ordinal as tiebreaker. One permutation is cached
per schedule and replaced on an epoch change. The independent
`shuffle_bytes` budget admits sorting before use. Neither the order
nor the sampling boundary depends on the communicator size.

## Update semantics

1. `initialize` draws FP32 masters from one global PCG64 stream,
   skipping directly to each owner's first coordinate. It rounds
   the forward table to the requested precision. A padding row, if
   configured, stays zero and cannot appear in any input history.
   An all-zero initial forward table has zero gradients in this
   tied model. The initializer rejects it. FTRL requires zero
   initialization and is therefore unsupported for this task.
2. Keep at most `Context.width` of the newest events. The coefficient
   of an event j steps before the last retained event is
   `decay ** j` divided by the sum of all retained coefficients.
   Cast the normalized weights to FP32. The distributed weighted
   embedding lookup pools in chronological order.
3. Rank the catalog against the FP32 pooled query. Suppress padding,
   the target and, by default, every ID in the retained prefix.
   Choose at most `Options.negatives` of the highest scores with
   smaller item IDs winning ties. An unopposed positive contributes
   zero loss. Each negative receives the same additive margin before
   dividing the logits by temperature.
4. Differentiate the sampled softmax with a fixed candidate set.
   The mean divides by the global number of targets. One transpose
   sends query adjoints through the weighted pooling tape. Another
   sends target and negative adjoints to their owners. The sparse
   optimizer sums these contributions before clipping, slot updates,
   weight decay and rounding. Each accessed row gets one visit,
   including rows with a zero total derivative.
5. All ranks vote on their local candidates. If any owner vetoes the
   numerical update, the result retains the old state and clock.
   Inspect `step.observation.applied` before advancing. A transport or
   validation exception instead aborts the group. Release the owned
   result independently of the input state.

The two routing tapes, retained scores and active host arrays are
charged against the managed operation budget. `ranker.Resources`
controls routing cardinalities, per-operation retrieval limits, tile
height and the number of optional explanation terms. Each compound
operation holds the group for its full sequence. Every worker must
participate in order, including workers with no queries or owned rows.

## Validation and online queries

`evaluate` gives each holdout target one unit of relevance. It reports
aggregate and per-cohort [ranking and exposure](b2_distributed.md).
The new cohort has targets absent from the retained context. Repeated
targets remain in the denominator even when exclusion makes them
unreachable. Validation obeys the tighter of the ranker's search
limits and the evaluation-specific per-batch limits. Each worker
encodes its full local holdout slice before scoring in bounded rounds.

`recommend` takes fresh local histories, truncated and normalized in
the same way as the training queries. Supply additional suppressions
as one `(offsets, ids)` pair with one bag per query. Empty sources use
an empty integer vector and offsets `[0]`. The assigned depths and
explanation flags must agree across ranks. An exhausted catalog gives
fewer candidates. Inspect `matches.counts` before selecting a position.

With `explain=True`, a second distributed lookup fetches just the
returned candidates. Each contribution is the corresponding normalized
FP32 weight times the dot product between that history row and the
candidate. The sum uses the original rows. The actual score uses the
rounded FP32 query, so `Explanation.residual` records the difference.
Contributions retain repeated positions and `by_item()` groups them by
ID. Only active candidates have explanations.

## Restart agreement

`save` writes a [direct sharded checkpoint](b2_distributed_checkpoint.md).
The label binds the corpus digest, sampling and objective settings,
optimizer definition and update count. Restore selects that exact
label and checks the stored optimizer clock. A different owner map,
worker count or search tile height is legal. Changing a learning
rate, history width, split, event, shuffle seed or global batch size
changes the label. Ownership changes can affect floating reduction
roundoff. Bytes of restored slots stay exact.

Use a separate private vault per training run. Labels identify the
recipe and step within this repository. They do not authenticate a
run or distinguish two manual branches with the same recipe and
clock. The application supplies the initial seed and radius only on
fresh initialization. Subsequent checkpoints carry the actual FP32
master weights. The same label cannot appear twice among retained
revisions. The vault's publication, recovery and retention rules apply.
