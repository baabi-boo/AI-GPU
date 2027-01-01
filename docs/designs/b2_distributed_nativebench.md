# Run rankbench with a native scoring engine

Select [owner scoring](b2_distributed_scorer.md) for specific groups
of a [rankbench study](b2_distributed_rankbench.md). A group opens one
engine in each fresh worker, uses it for all hard-negative searches and
held-out rankings, publishes a checkpoint when training and exits.
The next group can change the worker count, row placement and scoring
backend together. Model initialization, training order and checkpoint
identity stay independent of all three.

The host engine runs a compiled owner scan. The SimX engine runs that
scan on the RV64 tile simulator. Both use exact FP32 dot products
rounded to binary64 and a deterministic top-k order. The remaining
ranker, including forward table decoding to FP32, gradients and
optimizer updates, runs on the CPU. The managed boards use the
software driver. Collectives use local AF_UNIX sockets. The experiment
does not exercise physical boards or network links.

## Run a verified transition

Use a configured Linux application build with the [owner engine and
collective dependencies](b2_distributed_scorer.md#configure-and-check).
Use absolute paths in `PYTHONPATH`, `AIGPU_CCL_LIBRARY`, `AIGPU_DRM_LIB`
and `AIGPU_OWNER_LIBRARY`. Native workers have private working
directories, including separate simulator statistics paths. The
following example checks every returned candidate against independent
selection before the owners send their replies.
A second worker group restores the checkpoint to one rank and replays
the held-out predictions with the Python reference engine.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from aigpu_ccl import rankbench as rb, ranker

data = ranker.Sessions.from_sequences(
    ((1, 2, 3, 4, 3), (5, 6, 2, 5), (3, 4, 7, 9)), 10)
study = rb.Study(
    rb.Model(10, 4, dtype="float16", padding=0),
    (rb.Phase(2, 2, scoring=rb.Scoring("host", verify=True)),
     rb.Phase(1, 0)),
    ranker.Options(batch_size=3, negatives=2, seed=12),
    cutoffs=(1, 3), capacity=2, block_rows=3,
    limits=rb.Limits(call_ms=120000, phase_ms=600000))
assert rb.parse(rb.serialize(study)) == study
plan = rb.plan(study, data)
print(plan.phases[0].scoring.training[0])
with TemporaryDirectory() as directory:
    result = rb.run(study, data, Path(directory) / "vault")
    report = result.as_dict()
train, probe = report["phases"]
assert probe["before"] == train["after"]
assert "scoring" not in probe
summary = report["summary"]["scoring"]["host"]
assert summary["samples"] == 12
assert summary["compared"] == 60
assert summary["counters"]["launches"] == 0
print(summary)
```

The two updates each search three queries and return two slots per
owner. The two validation passes each contain three queries with three
slots per owner. Together they check 24 training pairs and 36 validation
pairs. Unfilled slots have the sentinel `(-1, -inf)` and count as
checked pairs. `verify=True` compares the full owner candidate list,
including the sign of zero, before shuffling it to the source ranks.
The reference ranking sees exactly the same decoded tiles. It retains
no additional copies of previous table tiles.

## Configuration

A study accepts an optional `scoring` object inside each phase. The
rankbench commands and [rankplan](b2_distributed_rankplan.md) read it
directly. Unspecified phases still use the Python reference path and
emit no extra keys. A selected backend is mandatory for its phase.
Errors propagate to the caller without switching backend.

```json
{
  "workers": 2,
  "updates": 1,
  "permutation": [1, 0],
  "scoring": {
    "backend": "simx",
    "verify": true,
    "fit": true,
    "block_threads": 4,
    "limits": {
      "host_bytes": 67108864,
      "device_bytes": 33554432,
      "products": 16777216
    }
  }
}
```

- `backend` must be `host` or `simx`. Omitting the policy differs
  from explicitly selecting `host`.
- `verify` and `fit` default to false. Verification repeats selection
  independently in Python. Adaptive fitting may reduce the configured
  `block_rows` to admit the array, device and managed tensor charges.
  It leaves query batches and the order of updates unchanged.
- `block_threads` defaults to one. The host uses one. SimX accepts an
  integer from 1 to 1024 subject to the actual launch capabilities.
- `limits` uses [the engine array and product limits](b2_distributed_owner.md).
  Each scan starts a fresh budget. Defaults are 256 MiB of host arrays,
  256 MiB of device arrays for SimX and 67,108,864 coordinate products.
  The host engine requires zero device bytes. Set `device_bytes=0` when
  constructing an explicit Python `owner.Limits` for a host policy. The
  configuration parser supplies zero when the host field is absent.
- The study's `limits.arrays` still applies to managed operations. A
  query batch can be rejected even when the engine alone has room.
  For slow simulated kernels, choose `limits.call_ms` long enough for
  a peer to wait for the busiest owner and `limits.phase_ms` long
  enough for the entire group.

Select SimX only with a matching RV64 build. Follow the
[device setup](b2_distributed_owner.md#build-and-check), including
absolute `AIGPU_OWNER_SIMX`, `AIGPU_OWNER_IMAGE` and runtime library
paths, and set `VORTEX_DRIVER=simx`. The parent checks requested
library versions, advertised capabilities, sizes and content digests
before creating a fresh vault. The kernel image is loaded in the
worker. A matching digest cannot establish compatibility. The library
and kernel must be trusted and unchanged throughout the experiment.
They are selected in the environment, outside the portable recipe.
This check is intended for reproducibility on a trusted local machine.

A failed group can already have published a revision. Inspect the vault
and follow the [recovery procedure](b2_distributed_rankbench.md) before
another run. Each successful transition checks the previous optimizer
and held-out observations before computing new updates.

## Interpret the plan and receipts

Planning requires no device or shared library. `Plan.scoring` gives
one schedule per selected phase. Its `training` demands cover the
entire update interval. Each `validation` demand covers **one**
held-out pass, either before or after training. Read-only phases have
no training demands. Each entry is indexed by owner rank.

The planner accounts separately for full batches and epoch tails.
For a batch with `q` queries on an owner with `r` rows and local
capacity `k`, the reply has exactly `q*k` records. The physical
scan considers at most `q*r*width` coordinate products. An owner
with no eligible rows before per-query exclusions has no launches,
buffers or replies. An owner with just padding still reports its
filtered positions.

The lower and upper bounds for canonical exclusions allow duplicates
in the context, repeated targets and global padding. Native queries,
heaps and exclusion lists stay resident across table pushes. For
one active SimX scan the expected transfer counts in bytes are

```text
upload   = 4*width*(q + r) + 40*q + 4*global_exclusions
download = 40*q + 16*q*k
```

Each launch rounds the query count up to a whole number of thread
blocks. The fixed-tile plan gives exact push and launch counts.
Adaptive bounds allow any feasible positive tile height up to
`block_rows`. Byte ranges describe required storage before admission.
The planner rejects a necessary violation of the engine limits.
The actual lists, managed buffers, worker availability and driver
capacity are checked at execution. Placement search charges every
prospective row as eligible for its row-only capacity bound so a
later permutation can place padding elsewhere.

After a run, inspect the following records.

- `phase.workers[rank].scans` records peak managed array charges,
  actual selected tile heights, fitting attempts and local owner
  profiles. A sample means one owner processing one query batch.
- `phase.scoring.stages` contains the profiles observed through the
  collective by every owner. The parent recomputes the same totals
  from private worker reports. It checks scan populations, exclusion
  conservation, packet sizes, transferred bytes and the timing and
  storage envelopes. The stage names are `before`, `train` and `after`.
  Only `before` is present in a read-only phase.
- `summary.scoring` separates backend totals and records the observed
  owner library and image digests. Each scan sums host wall intervals
  around processing individual tiles. `longest_ns` takes the maximum
  of these scan totals. `execution_ns` sums them across overlapping
  workers. Peak storage is for one owner. Neither quantity measures
  system-wide resource use.

[Rankcheck](b2_distributed_rankcheck.md) compares each schedule against
its rebalanced placement. It requires the same owner library and image
across all trials for a given backend. Every pair, including warmups,
must have the same number of eligible coordinates in each corresponding
stage. Its `scoring` report groups paired measurements by backend and
operation, pooling both validation passes per trial. Measured samples
exclude warmups. `rankcheck.audit` rechecks the stored profiles, plans,
checkpoint observations and derived summary using only the archive and
the original corpus. Keep the final report digest separately to pin
the archive.

## Test coverage

Use the environment from the first example and add the shared
chronological fixture path.

```sh
export PYTHONPATH="$SRC/tests/ccl/rankbench:$PYTHONPATH"
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/nativebench" -v
```

To include the RV64 cases, use the matching device environment above
and set `AIGPU_TEST_OWNER_SIMX=1`. The suite covers a host-to-SimX
restore followed by a Python probe, a second run comparing two fresh
SimX placements, byte accounting, process receipt damage and recovery
from a budget rejection before the first publication. The host-only
library rejection test uses the portable library as
`AIGPU_OWNER_LIBRARY`.
