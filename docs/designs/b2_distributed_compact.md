# Compact distributed scans and striped replay

The [distributed scorer](b2_distributed_scorer.md) can keep queries
and table rows in their stored scalar types through a collective
search. The host and RV64 engines decode the same bits during
scoring. No scale estimation, saturation or conversion to a smaller
format occurs on this path.

Use `retrieval.Scorer(engine, compact=True, queries="f16")` for a
table in its original storage and FP16 query matrices. Supply one
engine per active rank. Every member agrees on the same backend,
verification mode, query scalar, catalog and storage policy. A rank
with no assigned rows still receives queries and participates in
the candidate exchange.

| Setting | Effect |
| --- | --- |
| `compact=False` | The host widens managed table rows to FP32 before scoring. |
| `compact=True` | FP32, FP16, BF16, E4M3FN and E5M2 rows retain their table encoding. |
| `queries="f32"` | Sources supply FP32 as in the original API. |
| `queries="f16"` | Sources supply NumPy float16 matrices. |
| `queries="bf16"` | Sources supply BF16 as native uint16 bits or ml_dtypes bfloat16. |
| `queries="e4m3fn"` or `"e5m2"` | Sources supply the corresponding ml_dtypes FP8 format. |
| `queries="i8"` | Signed byte coordinates have unit scale. |

Use aligned C-contiguous matrices on a little-endian 64-bit host.
The optional [typed API](b2_distributed_owner_typed.md) is required
when selecting direct storage or a compact query scalar. The image
must support the selected types. The default FP32 query and widened
table mode remains compatible with original engine libraries.

Each source checks its matrix before distribution. Each member checks
the gathered shape, format and finiteness. Signed and unsigned integer
maxima expose both tails of compact nonfinite encodings without a
second floating-point matrix or a full boolean mask. All scores,
filter comparisons and row tie breaks retain their original semantics.
Verification independently widens the gathered coordinates and each
tile on the host, then compares all returned IDs and FP64 score bits.

`Index.search`, `Index.evaluate`, `Index.train`, batched searches and
`evaluation.Evaluator.run` accept the declared source format.
Hard-negative training widens the local queries for sampled softmax
after selection. Its derivative is with respect to those real-valued
coordinates. Quantizer gradients are outside this interface. The tied
history ranker produces FP32 queries and accepts direct catalog storage.

## Bound a scan

`retrieval.Limits(links=retrieval.Links(...))` provides five optional
per-rank, per-round byte ceilings. Zero permits only an inactive
direction. These limits are checked before gathering the corresponding
queries or launching an owner scan. Limits on products, arrays, socket
frames, tile sizes and exclusion counts still apply.

| Direction | Logical bytes |
| --- | --- |
| `gather` | Gathered query matrices plus eight bytes per canonical exclusion |
| `send` | Sixteen bytes per candidate slot on the owner |
| `receive` | Sixteen bytes per candidate slot returned to this source |
| `upload` | Active SimX queries and scanned rows, four bytes per exclusion and forty bytes per query |
| `download` | Active SimX owner slots and forty bytes per query |

Sentinel replies occupy slots. Padding rows inside an active shard
travel with the rest of the table. A shard consisting entirely of
padding has no slots and transfers no device arrays. Unchecked direct
scans reserve the table staging arrays in the original scalar width,
including a separate physical span allowance for strided layouts.
Verification reserves additional space for decoded data.

`Forecast.volume` independently predicts these amounts.
`Work.volume` checks the device payload against the receipt.
`Volume.summarize(records)` sums any collection of completed records.
Including every rank counts a gathered payload once per recipient.
`saved_gather` and `saved_upload` compare to FP32 expansion at the
same query counts and assignments. They do not predict another
scheduler's failures, peak memory or launch count. Collective counts
include self transfers. The actual socket report in `receipt.traffic`
also reflects routing, metadata and framing.

## Pack uneven exclusion lists

`Batches.search` bounds every query by the largest observed filter
list and assumes the largest possible local concentration for a source.
For highly uneven lists, `Packing(batches).search` instead distributes
one unsigned 32-bit exclusion count per query in source order. If all
lists are empty, only the source summaries are needed. Prefix sums
give the exact number of filtered IDs in any source interval.

The global schedule takes one query from each nonempty rank in rank
order, repeats and skips exhausted ranks. A round regroups its queries
by source for the actual scan. Every source's local order is preserved.
Each owner finds the longest next prefix fitting its actual constraints.
The group takes the shortest of those offers. This produces a minimum
number of scans among contiguous partitions of that fixed sequence.
Removing a prefix or suffix only reduces each member's query, exclusion
and candidate counts, so a previously feasible window stays feasible.
Any competing first cut is at or before the chosen cut. Dropping queries
already covered from its subsequent windows cannot increase their number.
Repeat the argument on the suffix.

This criterion concerns the admitted array and scan budgets. It does
not minimize wall time or model transport failure. The entire plan must
also fit `Packing.probes`, `Packing.planning_bytes`, `Batches.rounds` and
the session limits. The probe bound counts local interval attempts,
including a final peer-limited recheck. The planning bytes cover the
visible source summaries, length vector and proposal payloads. Python
objects, session framing and opaque runtime allocations are separate.
Each owner admits every interval before any engine work begins.
`Packed.choices` exposes each local proposal, the actual accepted prefix,
the capacities of all peers and the tied bottlenecks.

With no live session, use `packing.propose(rank, counts, lengths=vector,
position=first)` for a local forecast. Use canonical lengths after
deduplication and padding removal, as a contiguous source-ordered
uint32 vector. The proposed position is in the global striped order.
Use the actual physical layout when a table is strided.

## Reuse an order

The following host example places a long exclusion list on the first
query. A fixed conservative capacity requires six passes. Detailed
admission needs two. Reuse the resulting boundaries with new filters.

```python
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import aigpu_ccl as c
import aigpu_drm as d
from aigpu_ccl import embedding, owner, retrieval as r

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
table = embedding.Table.split((4, 5), 4, dtype=np.float16)
weights = np.arange(36, dtype="f2").reshape(9, 4)
limits = r.Limits(links=r.Links(gather=40))

def worker(session):
    with session, c.Group(session) as group, runtime.mock() as board:
        rank = group.rank
        queries = np.ones(((4, 2)[rank], 4), "f2")
        excluded = None
        if rank == 0:
            excluded = np.array([0, 4, 4, 4, 4], "u4"), np.arange(4, dtype="u4")
        with board.open() as file, file.reserve() as lease:
            local = table.local(rank)
            shard = local.upload(lease, local.extract({table.name: weights}))
            with shard, owner.Engine.host(os.environ["AIGPU_OWNER_LIBRARY"]) as engine:
                scorer = r.Scorer(engine, compact=True, queries="f16", verify=True)
                batches = r.Batches(r.Index(table, 2, scorer=scorer))
                ordinary = batches.search(group, shard, queries, exclude=excluded, limits=limits)
                exact = r.Packing(batches).search(group, shard, queries,
                                                  exclude=excluded, limits=limits)
                assert len(ordinary.rounds) == 6 and exact.passes == 2
                assert exact.matches.ids.tobytes() == ordinary.matches.ids.tobytes()
                assert exact.volume.saved_gather == 48
                record = exact.stripes.encode()
                schedule = r.Stripes.decode(record)
                assert schedule.ends == (1, 6)
                rerun = schedule.replay(batches, group, shard, queries, limits=limits)
                assert rerun.matches.ids.tolist() == [[8, 7]] * len(queries)
                assert rerun.volume.gather == 48
                return record

with ThreadPoolExecutor(max_workers=2) as pool:
    left, right = pool.map(worker, c.Session.local(2, 401))
assert left == right
```

`Stripes` retains source counts and global pass endpoints. Its encoding
uses the ASCII tag RPS1, rank count, pass count, one count per source
and each exclusive endpoint, with all integers little-endian uint32.
Together these values determine every source slice. They contain no
matrix data or handles. Use records from trusted local experiments.
The loader checks exact lengths, bounded ranks and passes, strict
ordering and full query coverage.

During replay, all members agree on the same encoded shape. Each
reports its current count of canonical filters per pass. The matrix
of counts costs four bytes per member per pass. The nominal planning
total adds one schedule record. Actual protocol traffic includes
the signature comparison on every member. The table, placement,
engine, filters and coordinate values may change. The number of
queries contributed by each source must stay fixed. Every interval
must still fit on its current owner. Replay performs no resizing.
Run a fresh packing pass when changing source sizes or to optimize
for a different distribution.

## Verification

First follow the [scorer build steps](b2_distributed_scorer.md#configure-and-check).
Retain those exports and run from the configured application build.

```sh
export PYTHONPATH="$SRC/tests/ccl/scoring:$PYTHONPATH"
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/compact" -v
```

Set `AIGPU_TEST_ML_DTYPES=1` for the extended matrix, and
`AIGPU_OWNER_V1_LIBRARY` to a pre-extension owner library for rejection
and compatibility checks. For the two-process RV64 test, use the
new typed engine and image, retain the SimX environment and set
`AIGPU_TEST_OWNER_SIMX=1`. Each worker owns its own simulator in a
private directory. The test compares BF16 cosine scoring and INT8
hard-negative training on FP16 rows with Python results, including
the full optimizer state and logical traffic. No accelerator board
or physical interconnect performance is measured.
