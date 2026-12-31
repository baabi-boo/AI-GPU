# Live changes to tensor and optimizer ownership

Use `aigpu_ccl.elastic` to move a running model among a fixed pool of
trusted local processes or threads. Workers can join or leave the
training group. Each active worker has a separate software board.
The optimizer, planning, packing and validation run on the host.
The distributed CCL library executes actual AF_UNIX collectives.
This path needs no intermediate checkpoint file. It requires live
source owners through the final handoff. After a lost process,
use [checkpoint recovery](b2_distributed.md) from a durable revision.

## Run a sparse training rotation

Use a configured Linux build and set `SRC` to the source root. Follow
the [distributed prerequisites](b2_distributed.md#build-and-check).
Run these commands from the build directory.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
make -j1 -C sw/runtime_b2/drm_api
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export PYTHONPATH="$SRC/sw/ccl/python:$SRC/sw/runtime_b2/python:$SRC/tests/ccl/managed:$PYTHONPATH"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/elastic" -v
```

The test suite includes four independent Python processes. A parent
of four workers runs two active training ranks, expands to three and
returns to two in a new order. One worker stays outside every
training group. The example below moves an update from workers
2 and 0 to workers 0 and 1. Both the table and the visit counters
move by row. Only one worker submits the gradient for row 3.

```python
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.elastic as el
from aigpu_ccl.embedding import Table
import aigpu_ccl.sparse as sp
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
policy = sp.Policy(sp.SGD(), rate=.25)
old = el.Cohort(sp.Optimizer(Table.split((3, 2), 2), policy), (2, 0))
new = el.Cohort(sp.Optimizer(Table.split((2, 3), 2), policy), (0, 1))
move = old.transition(new, limits=el.Limits(window=128))


def change(session):
    with session, c.Group(session) as parent, runtime.mock() as board:
        with board.open() as file, file.reserve() as lease, ExitStack() as refs:
            run = refs.enter_context(el.Run(parent, old, epoch=97))
            state = None
            if run.group is not None:
                opt = run.cohort.optimizer
                local = opt.table.local(run.rank)
                values = {opt.table.name: np.ones((5, 2), "f4")}
                with local.upload(lease, local.extract(values)) as source:
                    step = refs.enter_context(opt.initialize(run.group, source, lease))
                ids = np.array([3] if run.rank == 0 else [], "i4")
                lookup = opt.lookup(run.group, step.state, ids)
                seed = np.ones_like(lookup.output)
                state = refs.enter_context(
                    opt.step(run.group, step.state, lookup, seed, lease)
                ).state
            target = lease if run.worker in new.workers else None
            with run.advance(move, state, target) as result:
                if result.state is None:
                    return None
                fields = result.state.inspect()
                assert result.state.updates == 1
                return fields["master"]


with ThreadPoolExecutor(max_workers=3) as pool:
    parts = list(pool.map(change, c.Session.local(3, epoch=50)))
assert parts[2] is None
expected = np.ones((5, 2), "f4")
expected[3] = .75
np.testing.assert_array_equal(np.concatenate(parts[:2]), expected)
```

## Choose the membership

A `Cohort` associates a dense or sparse optimizer with parent worker
IDs in logical rank order. `Cohort.transition` computes their ordered
union and a `Migration` for just those workers. Query `arrays(worker)`
for the logical host admission charge and `storage(worker)` for
page-rounded new state on the destination board. Leave room for any
still-live inputs, snapshots, optimizer results, network buffers,
native programs and Python metadata.

Open an `elastic.Run` collectively on the parent CCL group. Specify
a fresh nonzero child epoch. Every change reserves the next two
epochs, one for the union and one for the next training group. Keep
the parent epoch outside this range. `run.worker` is the parent ID.
`run.rank` is the logical training rank. A standby worker gets
`run.rank is None` and `run.group is None`. An active worker borrows
the training subgroup. Finish all child work before advancing
or closing. Use a single owner thread for each run.

All workers call `run.advance` in the same order. Only old workers
supply an input state. Only new workers supply an output lease. A
worker in both groups supplies both arguments. Under the parent's
exclusive transaction the worker checks the transition, splits
private subgroups in explicit logical order, migrates its share on
the union and waits for parent agreement. Success replaces the
current training subgroup and closes the old child locally. Standby
workers can spend the whole migration inside the parent barrier, so
choose a `Call` timeout covering the slowest participant's work. The
timeout is per native operation.

A `Change` owns the received state and keeps separate parent and
union receipts. Use `change.state.retain()` before closing the
change to keep an active worker's output. A worker absent from
the union has no handoff. A departing worker has a handoff but no
state. A logical rank which owns no data still gets a usable state.
Earlier states are independent and caller-owned. Failure during
migration aborts the parent transaction and releases unpublished
storage. Recover with a fresh session. A crash during final delivery
can prevent some surviving ranks from learning the outcome. An
application needing a durable decision must save a revision.

## Explicit tensor and optimizer transfers

For an existing union group supply a `Bridge(before, after)`. Each
tuple lists physical union IDs in logical rank order. Their union
must cover consecutive IDs starting at zero. `Bridge.prefix` drops
or adds ranks at the end. A model can also move to an entirely
disjoint group using separate sets of source and destination IDs.

* `Ownership(source, destination, limits=...)` computes all nonempty
  intersections between two managed placements of identical global
  field types. `counts` is a rectangular matrix of logical byte
  volumes. `bind(bridge)` compiles transport. Use
  `transfer(group, schedule, shard, lease)` on the union. Versions,
  frozen inputs, signed strides, aliases, scalar bindings and opaque
  low-precision bit patterns follow the managed shard rules. A
  joining worker passes no source or version guards. A departing
  worker passes no lease. `Handoff.output` owns a fresh typed shard
  on each receiving worker, including an empty shard where applicable.
* `Ownership.choose(before=..., hosts=..., allowed=...)` solves a
  maximum-weight assignment over the eligible destination workers.
  Supply a mapping from selected logical destination ranks to
  sequences of permitted physical workers. Unlisted ranks can use
  any supplied host. The objective first maximizes local bytes, then
  maximizes the number of logical rank IDs preserved. The integer
  shortest augmenting path algorithm takes cubic time in the number
  of destination workers. `Infeasible` exposes a set of competing
  ranks and the smaller set of workers reachable from them.
* `Migration(before, after, bridge)` accepts optimizer programs with
  the same global parameter schema and numerical policy.
  `Migration.optimized` assigns workers using optimizer slot bytes.
  `run(group, state, lease)` reconstructs the source content identity
  from the captured slot bytes in old logical rank order. It
  rejects mixed histories, transports the slots, validates the
  counters and invariants and derives the destination identity in
  new logical rank order. All states use sealed board storage.
* Dense state includes the accumulation window, loss scaling clock,
  masters, moments and optional EMA. Obtain a replica with
  `after.evaluate` on the new group. An accumulated microbatch
  retains its original weight even if the following batch has a
  different worker count. Apply sample weighting before submission.
  Different future reduction orders can change floating point
  rounding. Sparse owners also rebuild the narrow model from
  transported FP32 masters. Finish any in-flight gradient tapes on
  their original state and ownership before migration.

## Bound staging

A worker copies retained intersections locally and sends the
remaining fields in name order as bytes. Each source-destination
pair forms one contiguous logical stream. Window boundaries may
split a scalar. A partial interval through a strided box decomposes
into complete slabs and at most two recursively cut boundary planes.
No contiguous temporary copy of the full box is needed.

With a per-direction window W, let M be the largest remote row or
column sum of the physical traffic matrix. Every schedule needs
at least ceil(M / W) all-to-all calls. The planner meets this bound
by recursively splitting a k-round matrix into parts of a and k − a
rounds. For each entry assign its floor share of a/k to the first
part. A bipartite integer circulation rounds selected fractional
entries up by one, respecting floor and ceiling shares of each row
and column. The fractional shares give a feasible flow. Integral
lower and upper capacities admit an integral solution. Both parts
therefore meet their respective marginal windows. The recursion
ends in a single bounded matrix per call.

`Limits` bounds intersections, positive blocks, number of rounds
and total window matrix cells. The default window is 4 MiB for
each direction per worker. Host array admission charges decoded
inputs, full local outputs and peak *simultaneous* packed send and
receive storage. Optimizer admission adds validation and weight
reconstruction. `Schedule.transferred` counts remote logical bytes.
`receipt.tensor_totals.payload_bytes` includes forwarding by the
chosen native algorithm. Per-worker socket counters include framing
and agreement. The minimum call count applies to this staging model.
It does not predict wall time, physical bandwidth or the number of
native link operations.

## Balance an active sparse table

`observe(parent, cohort, state, prior=..., quantum=...)` samples
the update counts of consecutive bins of rows. The last bin may be
short. Standby workers pass no states. With no baseline the profile
covers all successful updates. For a recent window use an earlier
state from the same optimizer trajectory and placement. The sampler
checks agreed identities, step order and counter differences.
Counter comparison alone cannot prove the ancestry of two distinct
snapshots. The caller selects the trajectory.

Only the owner-local visit counters are decoded from each snapshot.
The all-gather carries one 96-bit integer per occupied owner-bin
intersection. This preserves sums above 64 bits. Repeated occurrences
in one update count once per accessed row. A `Profile` can also be
constructed directly from workload estimates, combined with a
matching grid or coarsened before placement.

Pass `Balance(cohort, profile, workers)` a fixed order of
`Worker(physical, capacity, rate)` entries. Capacity is in rows.
The partitioner minimizes the largest ratio of work to worker rate
over contiguous cuts at bin boundaries. Work is a user-specified
integer cost per row plus an integer cost per visit. These quantities
are estimates, independent of measured socket traffic. A monotone
prefix feasibility check finds the optimal time threshold. For
maximum rate M, integer comparisons on a 1/M² time grid preserve
the ordering of all candidate rational loads.

Among equivalent peak loads a dynamic program maximizes the number
of rows retained at their old workers. Each owner's benefit is the
difference between two prefixes of its previous interval. A moving
maximum over feasible earlier cuts finds the best predecessor for
each end in linear time per worker. The cell budget bounds saved
predecessors. The result exposes the chosen intervals and exact
predicted peak as a fraction. Call `balance.transition()` to get the
actual byte schedule and check storage before moving.
