# Distributed scoring with owner engines

Use `aigpu_ccl.retrieval.Scorer` to run an exhaustive distributed
dot-product or cosine search on the [C++ or RV64 owner engine](b2_distributed_owner.md).
Each process owns a disjoint interval of table rows. Processes exchange
queries, filters, execution records and candidates over the existing
[local CCL transport](b2_distributed.md). Each source merges the best
candidates from each owner and returns exactly the same ID and score
layout as the Python search.

All ranks choose a backend explicitly and agree on verification mode.
The default `Index` still uses Python, including for negative squared L2.
Supplying a scorer for L2 is an error. The selected engine is borrowed.
Keep it open until all dependent calls return. Use a different engine
on each concurrently active rank, one SimX context per process and a
private working directory for each simulator. Bootstrapping, process
ownership and paths remain caller responsibilities.

For complete training groups, [rankbench can manage these engines](b2_distributed_nativebench.md)
across worker changes, paired measurements and checkpoint recovery.

The RV64 backend executes the owner heaps, filters and score arithmetic
on the B2 tile simulator. CCL transport, managed snapshot handling,
source merging, sparse routing and optimizer math run on the host.
By default the host decodes the table to FP32 before sending it to
the engine. See [compact scans and striped replay](b2_distributed_compact.md)
for direct typed inputs and per-direction payload limits. The managed
boards here are software devices. No link or hardware rates are inferred.

## Configure and check

Set `SRC` to the source checkout. Work in a configured application
build on a little-endian 64-bit Linux host with Python and NumPy.
Optional BF16 and FP8 tests require `ml_dtypes`.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
make -j1 -C sw/runtime_b2/drm_api
make -j1 -C sw/ccl/owner
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export AIGPU_OWNER_LIBRARY="$PWD/sw/ccl/owner/obj/release/libaigpu_ccl_owner.so"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONPATH="$SRC/sw/ccl/python:$SRC/sw/runtime_b2/python:$PYTHONPATH"
export PYTHONPATH="$SRC/tests/ccl/managed:$SRC/tests/ccl/retrieval:$PYTHONPATH"
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/scoring" -v
```

Set `AIGPU_TEST_ML_DTYPES=1` to include the additional table formats.
To run the two-process device case, first follow the
[RV64 build instructions](b2_distributed_owner.md#build-and-check).
Retain the variables above and the specified `AIGPU_OWNER_SIMX`,
`AIGPU_OWNER_IMAGE`, `VORTEX_DRIVER`, `VORTEX_DRAM_MODEL` and
`LD_LIBRARY_PATH` settings.

```sh
AIGPU_TEST_OWNER_SIMX=1 python3 -B -W error -X faulthandler -m unittest discover \
  -s "$SRC/tests/ccl/scoring" -p test_scoring_workers.py -v
```

That test starts two fresh interpreters. Each creates a host engine
and trains a sharded FP16 item model. Together they publish one
optimizer revision. They compute a second update and predictions
through the default Python path, restore the revision and repeat the
second update with the selected engine. They compare every optimizer
field, selected row, score, local loss, validation report and explanation.
A final cosine search exercises normalized scores and the zero query
case. The device test requires four real kernel launches per rank and
positive upload and download counters.

## Choose tiles and query batches

This example uses two local host engines and unequal query counts.
Both ranks store FP16 weights. Each snapshot transfer is limited to
16 logical bytes, so only two four-coordinate rows fit at a time.
The ranks propose different query batch sizes and agree on the smaller
one. Every query receives the same highest scoring two rows.

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding, managed, owner, retrieval
import aigpu_drm as d
import aigpu_drm.tensor as t


data = np.arange(36, dtype="f2").reshape(9, 4)
table = embedding.Table.split((4, 5), 4, dtype="float16").permute((1, 0))
runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
counts = (5, 1)


def worker(session):
    with session, c.Group(session) as group, runtime.mock() as board:
        rank = group.rank
        with board.open() as file, file.reserve() as lease:
            local = table.local(rank)
            shard = local.upload(lease, local.extract({table.name: data}))
            with shard, owner.Engine.host(os.environ["AIGPU_OWNER_LIBRARY"]) as engine:
                scorer = retrieval.Scorer(engine, fit=True, verify=True)
                index = retrieval.Index(table, 2, block_rows=4, scorer=scorer)
                budget = managed.Budget(tensor=t.Limits(bytes=16))
                limits = retrieval.Limits(queries=rank + 2)
                batches = retrieval.Batches(index)
                planned = batches.estimate(rank, counts, budget=budget, limits=limits)
                assert planned.forecast.plan.maximum_tile == 2
                queries = np.ones((counts[rank], 4), "f4")
                pages = batches.search(group, shard, queries, versions=shard.versions(),
                                       budget=budget, limits=limits)
                assert pages.proposal == planned
                assert pages.capacities == (2, 3)
                assert len(pages.rounds) == 3
                np.testing.assert_array_equal(pages.matches.ids, [[8, 7]] * counts[rank])
                np.testing.assert_array_equal(pages.matches.scores, [[134., 118.]] * counts[rank])
                return pages.profile(group=True)


with ThreadPoolExecutor(2) as workers:
    left, right = workers.map(worker, c.Session.local(2, epoch=153))
    assert left == right and left.compared == 24
    assert left.counters.pushes == 15 and left.counters.products == 216
    print(left)
```

### One batch

For `Index.search`, `Index.evaluate` or `Index.train`, pass the
scorer to the index at construction. `Index.forecast(rank, counts)`
checks one rank's resources without reading a table. Supply
`exclusions` as one total per source after deduplication, removal of
padding and insertion of any training targets. `limits` and `budget`
have the same meaning as in a search call. Supply the actual
`layout` for a strided input. Otherwise the planner assumes dense
row-major storage. During execution the layout always comes from the
captured shard.

`Forecast` separates the scan engine's host and device array plan
from the larger admission estimate in `work.arrays`. The latter
also includes the decoded tile, its staging span, query and filter
packs, the candidate shuffle and source merge. Verification adds
Python owner heaps and a second candidate output. The maximum
tile's logical bytes, bounding span and segment count are reported
individually. Array admission excludes Python object overhead, the
physical image, device context, compiled code, metadata records and
transport storage. Independent limits still govern those resources.

By default the requested tile height, capped at the physical row
count, must fit. With `fit=True` the planner finds the largest
admissible height by binary search. All other semantics and numerical
limits stay fixed. In a two-dimensional read view, physically adjacent
rows can coalesce separated column runs once the tile reaches a
minimum height. The planner computes this lower bound before searching.
`forecast.tiles()` reserves at least this many rows for each remaining
push. If even the minimum number of tiles cannot satisfy this
constraint, admission fails. The last tile uses only real rows. An
owner with zero rows or just padding has no pushes. An empty global
query batch also has no pushes.

### Larger datasets

`Batches` accepts an index with an explicit scorer. It captures one
immutable shard per owner before processing the first window. The source
can be a live or frozen managed shard with an optional shared context,
or a sealed optimizer state with its own identity. Use `versions` on
live inputs to guard against concurrent changes. The input query
matrix stays borrowed for the entire operation. Each rank retains its
own final results and canonical exclusions.

`Batches.estimate` takes the full source counts, canonical exclusion
totals and `peak`, the largest number of canonical exclusions on any
one query. It reserves the complete local answers and input buffers.
For each candidate global batch width it assumes the greatest possible
local query count and the peak filter count on every query. This bounds
the source receive size and owner query storage for any subsequence.
The largest admitted width is a conservative proposal. Uneven filters
can leave unused space. During the search each owner computes this
proposal for its actual limits. The smallest proposal wins. The
[evaluation schedule](b2_distributed.md#distributed-ranking-evaluation)
divides the queries fairly and preserves source order.

`queries`, `exclusions`, `products` and `rounds` on `Batches` bound
the complete operation. Input validation checks the raw local
exclusion count first. Each actual round must satisfy the separate
`retrieval.Limits`. An empty dataset has zero capacity, no rounds
and no profile. The proposal excludes initial filter canonicalization
and CCL transport limits. It does not reserve resources or force peers
to adopt the same array, layout, tile or thread settings.

## Verify and account for work

Each engine produces a candidate array in query-major order. With
`verify=True`, a Python heap independently evaluates every eligible
query and row using `math.fsum` on exact FP32 products. The library
checks all candidate bytes, including float signs and sentinel slots.
A mismatch reports the rank, global query position within the round,
slot, IDs and hexadecimal scores. It aborts the group before candidate
exchange. An incomplete engine cursor is canceled on scope exit.
A caller-owned cursor that was already busy remains owned by its caller.

Before shuffling candidates, each rank contributes 128 bytes of owner
accounting. Every peer checks headers, arithmetic counts, padding,
exclusion and selection totals, device bytes, launch counts and issued
threads. The record is for cooperating local processes. In particular,
timing and heap replacement counts cannot be independently reconstructed
from the request. The replacement count must fit the number of eligible
items beyond the selected prefix.

`work.execution` holds the forecast, engine receipt, local profile
and a group summary. The default Python path leaves this field unset.
`Profile.summarize` combines work from several batches, preserving
per-owner peaks and summing actual counts. To aggregate an entire
job use `group=True` with records from exactly one rank per batch.
`Pages.profile` and `evaluation.Result.profile` use this same convention.
Execution time is the sum of owner tile intervals and can include
simultaneous work across processes. CCL socket bytes, operation counts
and transport time remain separate on the managed receipt.

For a [next-item ranker](b2_distributed_ranker.md), pass
`ranker.Resources(scorer=scorer)` to `step`, `evaluate` or `recommend`.
Training reports the scan under `step.activity.search`. Holdout scans
appear in `validation.result.rounds`, and online queries report them
under `prediction.search`. The backend and verification bit must agree
within one operation. They are excluded from checkpoint identity so
subsequent calls can use another supported backend.
