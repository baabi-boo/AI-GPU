# Direct sharded checkpoint recovery

Use `aigpu_ccl.checkpoint.Vault` to restart a training run after all
workers exit. Every member of the old and new CCL groups needs access
to the same private directory on one Linux host. Each owner writes
its own immutable file. Any new owner can read the frames that
overlap its requested partition. The CCL group agrees on control
records and the publication outcome. The tensor bytes travel through
the filesystem. No leader needs a second copy of the global model.

This is host software using local AF_UNIX collectives and logical
shards backed by software boards. It assumes cooperating processes
and a trusted local filesystem with working flock, directory fsync,
hard links and atomic rename. It provides no cross-host replication,
remote recovery, board persistence or physical interconnect evidence.

## Run the checks

Follow the [configured build instructions](b2_distributed.md#build-and-check).
Set `SRC` to the source root and work in the Linux build directory.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
make -j1 -C sw/runtime_b2/drm_api
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export PYTHONPATH="$SRC/sw/ccl/python:$SRC/sw/runtime_b2/python:$SRC/tests/ccl/managed:$PYTHONPATH"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/checkpoint" -v
```

The tests launch independent groups of two, four and three CPython
workers. Each group resumes the previous sparse optimizer state,
trains one epoch and verifies its own revision. A separate dense
test changes ownership axes with a pending gradient window and
checks the subsequent update and counters against uninterrupted
training. The following shorter example moves a matrix from two
row partitions to three column partitions in fresh sessions.

```python
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as cp
import aigpu_ccl.managed as m
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
data = {"weight": np.arange(256 * 96, dtype="f4").reshape(256, 96)}
rows = m.Placement({"weight": m.Field.balanced((256, 96), "f4", 2)})
columns = m.Placement({"weight": m.Field.balanced((256, 96), "f4", 3, axis=1)})


def enter(session):
    with session, c.Group(session) as group, runtime.mock() as board:
        rank = group.rank
        with board.open() as file, file.reserve() as lease:
            if group.size == 2:
                local = rows.local(rank)
                with local.upload(lease, local.extract(data)) as shard:
                    saved = vault.save(group, rows, shard, expected=0, label="start",
                                       encoding=cp.Encoding(4096))
                    return saved.part.stored
            with vault.restore(group, columns, lease, revision="start") as loaded:
                view = loaded.output.arrays()["weight"]
                expected = columns.local(rank).extract(data)["weight"]
                np.testing.assert_array_equal(view, expected)
                return loaded.cost.bytes


with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=3) as pool:
    vault = cp.Vault.create(Path(tmp) / "model")
    stored = list(pool.map(enter, c.Session.local(2, 101)))
    read = list(pool.map(enter, c.Session.local(3, 102)))
    audit = vault.audit()
    assert audit.logical == data["weight"].nbytes
    assert read == [item.bytes for item in vault.estimate(columns)]
    print(sum(stored), sum(read), audit.frames)
```

The printed counts are owner bytes written, owner bytes read across
ranks, and frames in the original data. Repeated reads can increase
when every column slice intersects many dense row frames. Compare
`vault.estimate(placement)` for candidate target placements. Estimates
open only relevant owner indices. They do not verify the frame data.

## Save, restore and rewrite

* Every worker calls `save(group, plan, source, expected=...)`. Pass
  a `managed.Placement` and local `Shard`, a `training.Optimizer` and
  local dense state, or a `sparse.Optimizer` and local sparse state.
  Use zero for the first expected tip. Named labels are unique
  among retained revisions. An optional catalog generation guard
  also catches retention changes that leave the tip unchanged.
* Every worker calls `restore(group, plan, lease, revision=...)`. A
  revision selector is a label, an exact positive number or zero
  for the tip. Each returned context owns its local `output`. A new
  placement must cover exactly the same named logical types. Rank
  counts, boxes and owner order can change. Raw tensor outputs may
  request new packing settings. A worker with no logical elements
  receives a real empty shard. Use `retain()` for independent lifetime.
* An optimizer restore requires the same model types and update
  definition. The original masters, accumulators, moments, row visits,
  clock, schedules and pending gradients move as ordinary logical
  fields. Dense states can use `evaluate` to materialize model replicas.
  Sparse states include the narrowed local model. Identity covers the
  placement, so a change of ownership changes the identity even if the
  values are identical. Recreate input order, sampler progress and
  other application state separately.
* `rewrite(group, plan, expected=...)` reads a selected revision
  directly into host partitions and publishes a new one with the
  requested layout and encoding. The program kind and optimizer
  definition must match. This works without board leases. Supply
  `destination=other_vault` to publish to another private directory.
  The source read lock is released before taking the target write
  lock. `revision` and `generation` apply to the source observation.
  `expected` and `target_generation` apply to the target publication,
  including a rewrite in the same directory. This is a copy between
  observations. Source changes after the read remain independent.

A save captures each local input once, honoring optional tensor
`versions`. Each program and source must correspond to its own
logical rank. Applications must hold their chosen model version
stable on every rank. For optimizer states every worker reconstructs
the combined identity from the freshly written owner digests and
checks it against its prior state before any catalog commit. Mixed
optimizer histories fail. Ordinary tensor shards have no implicit
shared optimizer history.

## Files, limits and accounting

The little-endian `catalog.ags` holds a repository identifier, policy,
generation and consecutive retained revision records. A revision
resolves to one manifest and one part per nonempty owner using a
fresh 16-byte publication nonce. The manifest records the exact
PLM1 placement, optimizer metadata when present, owner sizes, table
checksums and logical digests. Each part concatenates only the
named dense fields in ASCII order. Aliasing, physical strides,
unbound bytes and page alignment do not enter the stream.

`Encoding(frame=262144, level=1)` bounds independent frames to a
power of two from 4 KiB through 16 MiB. Compression level zero
forces raw storage. Levels 1 through 9 store zlib output only when
smaller. Reads require the exact decoded length, one complete stream,
and agreement of stored and logical checksums. A frame can cross
fields or split a complex scalar. Recovery decomposes the relevant
C-order byte ranges into rectangular intersections and copies only
their overlapping coordinates. Every consumed frame is checked.
An owner that reads a complete part also checks the full logical
digest. These checks detect accidental damage. They cannot establish
authenticity or protect against a malicious participant.

There are at most 65,536 frames and 4 GiB of logical data per
original owner, a 32 MiB manifest and 1,024 retained revisions.
Existing tensor, board, placement and session limits also apply.
`managed.Budget` bounds the local logical arrays and operation
signature. The I/O charge allows four times the largest frame
needed by the rank for raw, short-read and codec buffers. Python
objects, codec internals, rectangular metadata, catalog and index
storage, device allocations and native communication use additional
memory. A frame table uses 12 bytes per frame plus a fixed header.

`Saved.part.stored` and `Restored.cost.bytes` include per-file indexes
and selected payload bytes. They exclude the manifest, catalog and
filesystem overhead. `Restored.cost.excess` counts decoded bytes
outside that rank's destination. `receipt.traffic` measures native
socket activity. `receipt.elapsed_ns` covers the CCL calls, excluding
application, compression and file operation time outside them.

## Publication boundary and failures

All ranks first agree on repository UUID, device and inode, elected
leader, schema, operation and revision guards. An elected leader
owns one directory flock for its group. Followers pin their own
descriptors and join under that lock. External readers take a shared
flock, writers an exclusive one. Session timeouts apply to transport
calls. They do not bound waiting for the filesystem or the flock.

After rank-local writes and fsyncs, every rank sees the same fixed
size owner descriptors. The leader stages and syncs the manifest,
installs it at a fresh name, syncs the directory and atomically
replaces the catalog. A final directory sync precedes any eviction.
An error can leave unreferenced files. Use `collect()` to list regular
orphan candidates, then `collect(remove=True, generation=...)` to
remove them under the writer lock. `resize` and `compact` require a
generation and always preserve the tip. Retention caps the sum of
committed owner files and manifests. Allow extra space for staging,
catalogs, failed attempts and deferred cleanup.

If the post-rename sync fails, the leader receives `CommitUncertain`.
If the commit is known durable but the group announcement fails,
the leader receives `Published` with the publication. Either failure
can appear to peers as a collective error. Reopen and inspect the
catalog before retrying in a fresh group. A member failure cannot
roll back a catalog already installed. A dropped owner during read
or failed upload discards unpublished local outputs. The caller
continues to own its previous shards.

## Maintenance without model execution

`audit()` validates all retained files under one read lock.
`verify(group, revision=...)` splits a single revision's complete
owner streams among current members, even if the number of workers
changed. Optional positive integer `speeds` weight the greedy
assignment by relative throughput. The schedule places larger
read-plus-decode costs first. It is a heuristic with no runtime
guarantee. `compare(first, second=0)` checks logical bits under one
catalog observation, holding only a pair of local partitions at a
time. It reports changed element and byte counts and the first and
last global coordinates in each field. NaN payloads and signed zeros
retain their stored distinctions. A finer optional comparison
placement reduces peak array requirements at the cost of possible
repeated frame reads.

For cross-vault comparisons, verified branches, selected row reads and
the offline command line, see [Checkpoint snapshots](b2_distributed_snapshots.md).
