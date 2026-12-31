# Local distributed collectives for B2 applications

Use this extension for tensor, expert and vocabulary parallel programs
with one rank per Linux process or host thread. The extension binds
the [private Unix socket transport](b2_runtime.md#local-process-transport-and-communicators)
to C17 and Python. Planning, tensor arithmetic, array storage and socket
I/O run on the host. A topology models route costs. These APIs measure
host traffic without claiming hardware links or device execution.
The [resident RV64 path](b2_runtime.md#resident-rv64-collective-kernels)
has a separate C++ API and build.

## Build and check

Use a configured build directory and set `SRC` to the checkout root.
The distributed library requires zlib, Linux with `pidfd_open` and
glibc with the GNU spawn directory extension. The Python layer needs
Python 3.10 or later with NumPy. Run these commands in the build tree.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export PYTHONPATH="$SRC/sw/ccl/python:$PYTHONPATH"
make -j1 -C tests/ccl/distributed check
make -j1 -C tests/ccl/distributed check SANITIZE=address,undefined
make -j1 -C tests/ccl/distributed check SANITIZE=thread
make -j1 -C tests/ccl/capi check
```

The release tests include C workers, Python worker threads, independent
Python processes using the same explicitly named shared library, and
comparisons against scalar and NumPy references. The two sanitizer
invocations exercise the C17 client and the underlying C++ implementation.
The last target builds and checks the portable in-process library. Its
symbol set remains separate. For additional BF16 and FP8 tests, install
`ml_dtypes` in the selected Python environment and run

```sh
python3 -B -W error "$SRC/tests/ccl/distributed/optional_dtypes.py"
```

## C17 lifetime and execution

Include [aigpu/ccl_transport.h](../../sw/ccl/include/aigpu/ccl_transport.h)
with `$SRC/sw/ccl/include` on the include path. Link `-laigpu_ccl_dist`
from the directory containing `$AIGPU_CCL_LIBRARY` and select that directory
in the dynamic loader search path. Check both `aigpuCclVersion()` and
`aigpuCclTransportVersion()` against the respective headers.

The distributed library exports the original 32 functions and 23
transport functions. Create all handles, including topologies and
plans, in the same library. The registries reject cross-library handles.
Use `aigpuCclRetain` and `aigpuCclRelease` for independent references.
Successful creates, local rank lookups, included subgroup splits and
metadata gathers each return one owning reference. After successful
lookup the object remains alive through the call even if another thread
releases the last external reference. User storage must remain valid
until return. Follow the [C error conventions](b2_runtime.md#c-ownership-and-errors).

| Task | API and lifetime |
| --- | --- |
| Run host threads | Call `aigpuCclOpenLocal`, retrieve each rank with `aigpuCclLocalRank`, then release the world. The world itself holds every endpoint open. |
| Use existing private socket pairs | Give `aigpuCclAttach` a full connected row with -1 at the local rank. Close the originals after successful attachment. |
| Exchange controls | Call `aigpuCclBarrier`, `aigpuCclLengths` or `aigpuCclCounts` in matching order. Counts are source-major. |
| Gather arbitrary byte records | Call `aigpuCclGatherRecords`, `aigpuCclGetDirectory` and `aigpuCclReadRecord`, then release the records. Embedded zeros and empty records are valid. |
| Reuse a tensor plan | Call `aigpuCclPrepare` once, retain the program and release the original plan. Use `aigpuCclGetProgram` to check agreement and packet limits. |
| Execute on one rank | Call `aigpuCclExecuteRank` with this rank's exact input and output sizes. A zero-byte buffer may be null. Input and output may alias. An optional outcome must have separate storage. |
| Observe or cancel | `aigpuCclGetProgress` and `aigpuCclAbort` can run during an active collective. Cancellation is permanent. |

Use trusted participants only. Frame checksums detect damaged data.
They provide no authentication. A rank can serve one collective at
a time. All members submit the same operation and tag in sequence.
The default call deadline is 30 seconds and the maximum is 24 hours.
Inspect the [manifest and socket counters](b2_runtime.md#agreement-and-traffic)
separately from modeled timing. Native validation of local sizes
precedes sequence reservation. On such a local error, correct the
input and enter the pending call or abort the group. Failure after
reservation aborts that rank. Recovery requires a fresh session.

The C interface publishes a tensor output and optional outcome after
the rank receives a successful decision. A crash during that last
broadcast can leave a subset of ranks committed. Use application
checkpoints for durable recovery. Never infer global rollback from a
failed local call.

## NumPy groups

Use `Session.local` to exercise the same private sockets from threads.
Each worker owns one rank. Use a context manager for every session and
group. The group borrows its session, takes an independent topology
reference and caches reusable native programs. A local Python error
after a group operation starts aborts the session to wake peers.

```python
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import aigpu_ccl as ccl


def worker(session):
    with session, ccl.Group(session) as group:
        rank = group.rank
        inputs = np.full((2, rank + 1), rank + 1, dtype=np.float32)
        result = group.all_gather(inputs, axis=-1, call=ccl.Call(tag=7))
        np.testing.assert_array_equal(result.output, [[1, 2, 2], [1, 2, 2]])
        assert result.request.lengths == (1, 2)
        return result.traffic_bytes


sessions = ccl.Session.local(2, epoch=41)
with ThreadPoolExecutor(max_workers=2) as pool:
    assert all(pool.map(worker, sessions))
```

A `Group` takes one rank's contiguous aligned array. Supply `None`
on ranks without an input to `scatter`, `broadcast` or `send_receive`.
Other methods include `all_reduce`, `reduce`, `gather`, `reduce_scatter`
and `all_to_all_v`. Give `all_to_all_v` one destination-ordered count row
and a tensor packed in that order. The result is source-ordered.
A present but empty input still has its required shape and dtype.
Use exact native little-endian storage. Supported NumPy types are
`float32`, `float16`, `int8` and `uint16` for raw BF16 bits. The optional
`ml_dtypes` types are `bfloat16`, `float8_e4m3fn` and `float8_e5m2`.
Every worker uses the same storage type, even for raw and typed BF16.

Each method first exchanges shape and operation metadata. All members
derive one `Request`, then execute it with full native manifest agreement.
The returned `GroupResult` includes both reports. `traffic_bytes` sums
local stream bytes in both directions, including control messages.
Each round gets the specified timeout independently. Local validation,
program compilation and Python callbacks have no wall-clock deadline.
The cache defaults to 16 programs and 64 MiB of serialized agreement
data. Compiled schedules and Python object overhead are extra. Inspect
`group.cache` or call `group.trim()` between operations.

For static shapes, compile a `Plan` and use `Program.prepare(plan)`
followed by `session.execute(program, inputs)`. This skips dynamic shape
discovery. Close the program after its last use. Low-level session
methods allow correction of local preflight errors before entry.

## Process jobs and partitions

`Worker.python(path, arguments, directory=...)` uses the current
interpreter. `Worker.module` runs a dotted import. For other executables
supply an absolute path and literal arguments to `Worker`. The launcher
uses no shell. A worker may have at most 4,096 user arguments. The
executable, directory and argument strings together, including string
terminators, may use at most 1 MiB. System limits can be lower.

Launch one worker per rank with `Job.launch(workers, epoch)`. In each
trusted child consume the appended final argument exactly once with
`Session.join(sys.argv[-1])` or `aigpuCclJoin`. Each child inherits the
environment, standard streams, signal mask and ordinary descriptors
without close-on-exec. Give children private working directories for
files with fixed names. Size descriptor limits for the full socket mesh.

The parent owns direct child reaping and must use default SIGCHLD
handling. `job.wait(timeout_ms, grace_ms=250).check()` raises
`WorkerFailure` on timeout, cancellation or worker failure. Inspect the
per-rank PID, exit code and signal in the report. At failure the parent
sends SIGTERM to remaining direct children and escalates to SIGKILL
after the grace period. Only one waiter may be active. `job.cancel()`
can interrupt a wait. The final reference to a live job kills and reaps
remaining direct children. Descendants are outside the job. Reaping
may exceed the deadline. See the [worker example](../../tests/ccl/distributed/worker.py)
and [parent launcher](../../tests/ccl/distributed/test_job.py).

`session.split(epoch, color, key)` creates a fresh independent session
for each color, ordered by key and parent rank. Pass `None` for color
to participate without joining a child. Close each returned child.
`MeshLayout(("dp", "tp"), (2, 4))` defines row-major placement for
eight ranks with optional permutation. A line varies its selected axes
in order, with the last axis varying fastest. In
`with ProcessMesh(session, layout, 101) as mesh`, `mesh["tp"].group`
is the local four-rank line, and `mesh["dp"].group` is the two-rank
line. Supply `axes=["tp", ("tp", "dp")]` to request those two specific
groups. Each selection consumes one consecutive epoch from the supplied
start, excluding the parent epoch.

Mesh construction checks placement agreement and the induced topology
of each line. A disconnected subset fails construction. Failure aborts
the parent and releases partially constructed children. After successful
setup the parent remains caller-owned. Children can progress and abort
independently. Finish all local calls before closing the mesh, which
owns the child sessions and groups.

## Moving tensor shards

`ShardMap` describes a disjoint, complete rectangular cover of a tensor
with one possibly empty box per rank. Use `split` for contiguous axis
partitions, `tiled` to map distinct tensor axes to Cartesian mesh axes,
and `root` to place the entire tensor on one rank. `Redistribution`
intersects transposed source boxes with destination boxes. For example,
`Redistribution(src, dst, order=(2, 0, 1))` transposes and changes
ownership in a single variable-size all-to-all.

```python
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import aigpu_ccl as ccl

src = ccl.ShardMap.split((3, 4), 0, (2, 1))
dst = ccl.ShardMap.split((4, 3), 0, (1, 3))
move = ccl.Redistribution(src, dst, order=(1, 0))
dense = np.arange(12, dtype=np.float32).reshape(3, 4)


def worker(session):
    with session, ccl.Group(session) as group:
        inputs = src.extract(dense, group.rank)
        result = move.run(group, inputs)
        np.testing.assert_array_equal(result.output, dense.T[dst.local(group.rank).slices])
        recovered = move.inverse().run(group, result.output)
        np.testing.assert_array_equal(recovered.output, inputs)


with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(worker, ccl.Session.local(2, epoch=42)))
```

Each rank agrees on the complete geometry, packs its own intersections,
exchanges flat typed tensors and unpacks into a private local result.
A barrier precedes publication. `output` may alias `inputs`. The
`buffer_bytes` budget defaults to 1 GiB for the packed input and two
output arrays together. Native schedules, socket buffers and control
metadata are separate. `work(rank, dtype)` gives logical bytes including
self copies. The inbound and outbound fields exclude self copies.
Actual transfers may include forwarding through other ranks.

## Expert routing

`ExpertProgram.prepare(group, owners, ids, weights)` takes one local
`[tokens, top_k]` pair of integer IDs and FP32 nonnegative gates.
Ranks may have different batch sizes and lane counts. Choose a shared
capacity per expert or a vector indexed by global expert ID. Zero gates
are suppressed. Positive candidate records go to their owners. Each
owner admits at most its capacity across all sources, using descending
score or first arrival in logical rank, token and lane order. Ties use
that logical order. Owners return acceptance masks before activation
traffic begins. Optional normalization divides each accepted gate by
the sum of accepted gates for its token.

Preparation consumes six rounds for configuration, candidate exchange,
mask exchange and accepted counts. It checks a common assignment limit
of 1,048,576 by default, counting all slots including suppressed ones.
The configuration record needs `22 + 5 * experts` bytes per rank.
Raise `Limits.metadata_bytes` and `Limits.gathered_bytes` for large
directories, including high-rank shard geometries.

`batch = program.dispatch(inputs)` produces a grouped activation array.
Use `program.target.slices` to identify owned experts and their local
row intervals. `program.combine(outputs)` reverses the route, accumulates
in original lane order in FP64 and returns FP32 token outputs. Tokens
with no accepted lanes produce zeros. `program.run(inputs, expert)`
performs both exchanges and calls `expert(global_id, rows)` once per
nonempty expert. Supply `output_shape` and `output_dtype` if the results
differ from the inputs. Use a different session for nested collectives
inside a callback. A final barrier checks that all ranks completed
combination before returning.

The default 1 GiB `buffer_bytes` limit applies individually to expanded
activation and result arrays and to the FP64 token accumulator. Routing
metadata, native workspaces, intermediate conversions and callback
allocations are separate.

## Vocabulary projections

`Vocabulary(group, lengths)` assigns each rank one contiguous, possibly
empty, range of class IDs. The global vocabulary must be nonempty.
Pass an aligned dense array with local class width on its last axis.
`top_k(logits, k)` returns descending scores, uint32 global IDs,
FP64 log probabilities and the log partition. Ties favor lower global
IDs. `cross_entropy(logits, labels, root=0, gradient=True)` broadcasts
one set of integer labels supplied only at root. Pass `None` elsewhere.
The default ignored label is -100. All rows have predictions. Ignored
rows contribute zero loss, zero target log probability and zero
gradient, and are excluded from mean and accuracy.

Each chunk gathers up to `k` candidates from each rank and three FP64
statistics per rank and row. The latter hold the exponential tail
excluding the winning class, sum of score gaps and selected-label gap.
Keeping the winner separate preserves a small residual even when
`1 + tail` rounds to one. For smoothing `s` and class count `V` the
per-token objective is `log1p(tail) + (1-s) * selected_gap + s * sum_gap/V`.
The optional local FP32 gradient differentiates the unreduced loss.
Divide it by the active count for a mean with a nonzero denominator.

The default chunk length is 64 rows. Limit the number of chunks,
returned array bytes and individual gathered array bytes with
`chunk_limit`, `result_bytes` and `exchange_bytes`. Their defaults are
4,096, 1 GiB and 128 MiB. Local decoding, sorting, FP64 work arrays and
native schedule memory are separate. The transport reports identify
each chunk's candidate and statistics rounds.

## Tensor-parallel feed-forward layers

The C++17 [MLP interface](../../sw/ccl/include/aigpu/ccl/mlp.hpp) splits
the hidden channels of a [feed-forward block](../../sw/libs/aigpu_dnn/ffn/native.h)
across ranks. Each rank runs its complete projection and pullback on
its own shard. One FP32 sum all-reduce communicates the result and the
requested derivatives of shared inputs. `Model::host` runs the local
arithmetic on the CPU. The [resident interface](../../sw/ccl/include/aigpu/ccl/resident_mlp.hpp)
runs the FFN sequence and collective arithmetic on a live RV64 device
per process. Both paths use the same Unix socket protocol. Transport and
replica checks use host memory. This tests software tensor parallelism
across independent SimX processes. It gives no physical interconnect
measurements.

### Shape and placement

Compile `mlp::Model` with a CCL topology, a full `aigpu_ffn_shape` and
an optional `mlp::Strategy`. The topology's rank count determines the
number of shards. Each rank gets at least one hidden channel. By default
the first ranks take any remainder. Explicit widths must sum exactly
to the full hidden dimension. `strategy()` returns the resolved widths.
Choose the owner rank independently of the channel split.

| Operand | Local input | Local derivative |
| --- | --- | --- |
| X, normalization gain and offset, output channel scale | Full replica | Sum of partials on every rank |
| Gate and up matrices | Consecutive rows | Same rows |
| Gate and up biases | Consecutive entries | Same entries |
| Down matrix | Consecutive columns, packed without gaps | Same columns |
| Down bias and residual | Owner only | Owner only |
| Upstream | Replicated if any non-owner-only gradient is requested, otherwise owner only for a pullback | None |
| Hidden keep mask | Consecutive columns | None |
| Output keep and enable masks | Full replica | None |
| Result | None | The result itself is replicated |

Each `Field` describes an operand rectangle in the full row-major array.
Absent operands have zero size. Non-owning ranks retain the global shape
of an owner-only operand with zero local elements. Inputs use owned
contiguous vectors. An omitted array is empty. Every float must be finite
and mask bytes must be zero or one. The ABI requires little-endian FP32.
`split` packs a dense input for one or all ranks. `assemble` and `combine`
are offline input and result reconstruction utilities for callers already
holding every shard. They verify replicas byte-for-byte. They do not
communicate. `reference` executes a dense host block with an independent
frame budget.

The first reduction segment is the token output, followed by replicated
derivatives in operand order. The bias term in the down projection and
the residual are included exactly once. Local hidden arithmetic follows
the checked FFN sequence, including clipping, normalization, checkpoint
replay and mask placement. Each local result is rounded to FP32 before
the widened reduction. Overflow at either publication fails the call.
This rounding can affect cancellation substantially. For example, a
partial of 16,777,216 plus an owner bias of 1 rounds to 16,777,216. A
second partial of −16,777,216 then leaves zero. The dense reference
can preserve the unit difference.

### Layer protocol

Use trusted participants, one dedicated communicator and the same rank
order throughout. Keep inputs stable and order operations externally.
A layer call uses one tag and consumes several communicator sequences.

1. Validate the local arrays and gather the exact configuration, backend,
   widths, owner and comparison geometry.
2. Compare each replicated input in bounded chunks with a metadata
   all-gather. This includes each byte of X and any shared upstream.
   Gate, up and down weights stay local. The comparison is intended for
   correctness and can dominate communication for large inputs.
3. Run the local FFN and pack the contiguous partial result vector.
4. Execute the CCL program with its canonical manifest and group decision.
   Successful returns include the agreement bytes, rounds and traffic,
   the reduction report and global work, and elapsed host nanoseconds.

The default comparison chunk is 16 KiB. Choose 1 through 65,536 bytes.
The largest chunk and the manifest must fit the communicator's per-rank
metadata limit and their directories must fit the aggregate limit. The
directory overhead is four bytes times the rank count plus four bytes.
One steady-clock deadline covers the layer, checked at transaction
boundaries and before device passes. Local arithmetic and running DMA
cannot be preempted. Transport waits round the remaining interval up to
milliseconds. After layer entry a failure aborts the session. Concurrent
use of the same resident binding is rejected before entry. A lost final
decision has the same partial-commit caveat as the C++ transport. Use a
fresh communicator to resume.

### Resident execution

Use one process per SimX rank, individual working directories and one
externally ordered native queue. Load a trusted image containing
`aigpu_ccl_resident_v1` and the required FFN entries. The implementation
expects RV64 with F and D and eight lanes per warp. Prepare with
`Resident::prepare(model, rank, module, pool, queue, limits)`. The call
resolves the required kernels, constructs the argument blocks, checks
device budgets and uploads the resident mapping tables. CCL plans,
native launch descriptors and private scratch remain reusable. Each
invocation uploads all local inputs, including weights.

`workspace()` reports requested bytes before page rounding. It includes
the local frame, lane reports, outgoing partials, the CCL workspace and
one output set. Additional live results require additional pool storage.
Native kernel arguments, host-side copies and queue staging have their
own limits. One queue submission must fit a complete launch descriptor.
The transfer path can split a data array or a report across submissions.
The per-rank FFN frame budget is independent of the total device budget.

Every launch clears completion words and poisons its metric records.
Before the next launch, the host checks all worker statuses, conversion
metrics and the number of output stores. `Dispatch` counts physical
queue uploads of FFN arrays, report downloads and copies from staging
into the partials and private results. It excludes the collective's
separately reported transfers and application readback. After a successful
decision each result owns its device slices. A later execution cannot
reuse those slices until the last copy of the corresponding buffer is
released. `ResidentResult::read` performs an explicit synchronous host
copy. No device failure invokes the host FFN implementation.

### Checks

Run from a configured RV64 `aigpu-b2-tile` build tree. The host tests
use the checked kernel headers and a C++17 compiler. They do not need an
open device. The resident test also requires built Vortex2 kernel and
SimX runtime libraries. Set `VORTEX_RT_LIB` and `VORTEX_KN_PATH` only
when using matching libraries in another build tree.

```sh
make -j1 -C tests/ccl/parallel check-host
make -j1 -C tests/ccl/parallel check-host SANITIZE=address,undefined
make -j1 -C tests/ccl/parallel check-host SANITIZE=thread
VORTEX_DRAM_MODEL=bank make -j1 -C tests/ccl/parallel check-native
```

The [host numerical checks](../../tests/ccl/parallel/test_numeric.cpp)
use a separate scalar formula and central differences. The
[protocol tests](../../tests/ccl/parallel/test_protocol.cpp) cover
mismatched plans and bytes, overflow, cancellation, budget exhaustion
and concurrent independent sessions. The [native workload](../../tests/ccl/parallel/test_native.cpp)
launches two real workers with uneven projection widths, compares all
outputs and requested derivatives against host results, keeps the first
result live over replay, checks queue accounting and requires both ranks
to reject an overflowing projection. Reported hardware counters are
samples from individual simulator instances.

## Sharded software-board tensors

The [managed extension](../../sw/ccl/python/aigpu_ccl/managed/__init__.py)
joins the [software-board runtime](b2_runtime.md) and distributed CCL.
It operates on typed snapshots or live bundles. Transfers stage logical
data in host arrays and run through native CCL over private Unix sockets.
Each worker controls its own board, file and lease. Use trusted workers
and a trusted local store. No PCI device or running kernel module is
needed. The separate SimX resident interfaces above do not participate.

Build both libraries in a configured tree. Set `SRC` to the source
checkout and use absolute paths, including for subprocess launches.

```sh
make -j1 -C sw/ccl/capi DISTRIBUTED=1
make -j1 -C sw/runtime_b2/drm_api
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release-dist/libaigpu_ccl_dist.so"
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export PYTHONPATH="$SRC/sw/runtime_b2/python:$SRC/sw/ccl/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/managed" -v
```

This example places rows under per-rank storage limits and moves them
to column shards. Each worker constructs only its own input rows.

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np
import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_drm as d
import aigpu_drm.tensor as t

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
fields = t.Schema({"weight": t.Layout((5, 7), np.float32)})
sites = m.Resources([m.Capacity(4096, rate=2), m.Capacity(4096)])
split = m.PartitionPlan(fields, sites, {"weight": m.Rule((0,), quantum=2)})
target = m.Placement.partition(fields, 2, {"weight": 1})
exchange = m.Exchange(split.placement, target)


def worker(endpoint):
    with endpoint, c.Group(endpoint) as group:
        rank = group.rank
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            box = split.placement.local(rank).box("weight")
            rows = np.arange(*box.slices[0].indices(5), dtype=np.float32)
            values = rows[:, None] * 7 + np.arange(7, dtype=np.float32)
            with split.upload(rank, lease, {"weight": values}) as part:
                with exchange.run(group, part, lease, versions=part.versions()) as result:
                    return result.shard.arrays()["weight"]


with ThreadPoolExecutor(2) as pool:
    columns = list(pool.map(worker, c.Session.local(2, epoch=88)))
expected = np.arange(35, dtype=np.float32).reshape(5, 7)
np.testing.assert_array_equal(np.concatenate(columns, axis=1), expected)
```

### Layout and planning

A `Placement` assigns one `Field` per ASCII name. Each field has
one rectangular box per rank. Boxes cover the global array exactly
once. A scalar has a single owner and keeps shape `()`. Empty boxes
have no local tensor. Empty ranks join the same protocol as every
other worker. `Placement.partition` splits all nonscalar fields
along axis zero by default. Supplying an axis mapping puts unlisted
fields at the designated root. Use `Field.tiled` for a mesh or
`Field.split` for uneven lengths. The planner limits the product of
field count and world size to 32,768.

`PartitionPlan` visits fields in the packer's ASCII order. Each
`Rule` lists split axes or whole ownership, eligible ranks and a
split quantum. The final block may have a residual length. For each
possible tail owner and axis, the planner finds the smallest integer
threshold that admits all equal-sized blocks. A member's load is
its logical byte count times 2²⁰ divided by its supplied rate, rounded
up. Equal thresholds favor earlier eligible members. Among these
candidate assignments it minimizes peak load, then total page charge,
then slab count. It fixes that assignment before the next field. An
`Infeasible` exception describes the failing prefix. Different earlier
choices could admit the same model.

Rates are application inputs. They do not measure a board. The storage
model accounts for field alignment, per-slab bounds, slab count and
whole pages. Final charges are checked against a separate `PackingPlan`.
Subtract other live allocations from the provided capacities. Placement
does not reserve a lease, supply workspace, or account for competing
writers. Use `PartitionPlan.upload` to honor its chosen packing policy.

### Transfer contracts

Use `placement.local(rank).bind(bundle)` to retain a live input, or
bind an immutable `Snapshot`. An empty input uses `bind()`. Live
reads capture one coherent local image, including aliases and negative
strides. Pass the result of `versions()` for optimistic checking.
Coordinate rank updates in the application when a single training
step must be represented on all ranks. Local capture times may differ.

`Exchange` intersects the boxes for every destination field with its
chosen source, flattening the resulting byte ranges into one native
all-to-all request. A `Select` can transpose axes, rename a field, or
reuse its source for several outputs. Inversion requires a bijection.
All values travel as raw storage bytes, including signed zeros, NaN
payloads and optional low-precision encodings. Use `bits=True` to
avoid a dependency on optional NumPy scalar packages. Each output has
fresh dense storage. Aliasing relationships are discarded.

Every rank agrees on an operation, exact field formats, boxes and
bindings before transferring data. Signatures use bounded metadata
chunks of at most 16 KiB. One `Call` tag applies throughout and the
timeout is per native round. Each rank uploads its private result
before the readiness barrier. A failure during a group transaction
aborts that session. Open a fresh session after failure. Treat results
as context managers. A retained result or extracted bundle owns an
independent reference.

`Schedule.work` separates logical source, packed, received and
self-transfer bytes. `Budget.arrays` charges decoded source arrays,
both packed buffers and the unpacked destination arrays. It excludes
image, host scratch, native program, transport and board memory.
`Receipt.traffic` reports local socket counters. `tensor_totals`
sums the global program statistics once per data round. Forwarding
can make the latter's payload exceed direct inter-rank demand.
`elapsed_ns` sums the rank's native round durations, excluding the
Python work and file operations between rounds.

### Recovery across changes in rank count

A `Checkpoint(placement, root)` saves a dense global image and can
restore a matching logical schema into any new placement. Every
worker calls `save(group, shard, expected=tip, label=name, ...)`.
Only the selected leader supplies the `store` and `scratch` lease,
created through the same runtime. The global image must fit that
leader's budgets, including 16 MiB per slab and 96 MiB packed storage
by default. After a successful gather and readiness barrier the
leader publishes via `Store.capture` with the requested tip and
optional catalog generation. Store retention and incremental
encoding policies apply normally.

Successful workers receive a `Token` with the selected revision,
catalog generation, expanded size, state checksum and label.
`load(group, lease, revision=...)` takes a numeric revision, a
retained label, or zero for latest. Only the leader supplies the store.
Selection pins a revision number. Concurrent retention can make
a selected revision unavailable, causing a failed load.

A lost final decision can leave a durable revision even when peers
report failure. The leader raises `Published` if the return from
publication succeeded but the announcement or acknowledgement then
failed. A store directory sync failure after rename has the separate
`CommitUncertain` contract. Inspect the durable catalog before any
retry. The [checkpoint tests](../../tests/ccl/managed/test_checkpoint.py)
exercise a real cancellation after publication and a three-process
save followed by a two-process restore with new field axes.

## Replication and reduction of managed tensors

The [replica extension](../../sw/ccl/python/aigpu_ccl/replicated/__init__.py)
uses the managed tensor and CCL libraries from the preceding example.
A `ReplicaPlan` groups several tensor fields into data buckets. It
retains an explicit `Placement` for ordering, even when all workers
hold full replicas. Use `input(rank)` and `output(rank)` to get the
exact required local layouts before allocating any storage.

| Operation | Input | Output |
| --- | --- | --- |
| `all_gather` | Owned shards | Full replicas |
| `gather` | Owned shards | Full result at root |
| `broadcast` | Full input at root | Full replicas |
| `scatter` | Full input at root | Owned shards |
| `reduce_scatter` | Full inputs | Owned reduced shards |
| `reduce` | Full inputs | Full reduction at root |
| `all_reduce` | Full inputs | Full reduced replicas |

In this example three workers reduce FP16 inputs to uneven FP32
column shards and use one all-gather to reconstruct identical full
results. The input weights in a replica reduction may differ by rank.

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np
import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.replicated as rp
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
fields = m.Placement({"gradient": m.Field.balanced((2, 7), "float16", 3, axis=1)})
with c.Topology.uniform(3) as network:
    choice = rp.choose(fields, "reduce_scatter", network,
                       reductions=rp.Reduction("mean", promote=True),
                       widths=(16, 32, 128), constraints=rp.Constraints(launch_ns=500))
scatter = choice.plan
gather = rp.ReplicaPlan(scatter.result, "all_gather")


def worker(endpoint):
    with endpoint, c.Group(endpoint, options=choice.options) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            gradient = np.full((2, 7), group.rank + 1, dtype=np.float16)
            local = scatter.input(group.rank)
            with local.upload(lease, {"gradient": gradient}) as source:
                with scatter.run(group, source, lease) as part:
                    choice.forecast.check(part.receipt)
                    with gather.run(group, part.shard, lease) as replica:
                        return replica.shard.arrays()["gradient"]


with ThreadPoolExecutor(3) as workers:
    for value in workers.map(worker, c.Session.local(3, epoch=53)):
        assert value.dtype == np.float32
        np.testing.assert_array_equal(value, np.full((2, 7), 2, np.float32))
```

### Bucket formation and checks

Supply one `Reduction` or a complete name-to-rule mapping for an
arithmetic operation. Supported operations are sum, product, minimum,
maximum and mean. The default rejects overflow. Explicit saturation
uses the CCL endpoint conversion policy. The supported numeric inputs
are FP32, FP16, BF16, E4M3FN, E5M2 and signed INT8. Promotion converts
inputs through native CCL before reduction and publishes FP32 in
`plan.result`. A BF16 field can use raw uint16 storage without
`ml_dtypes`. A field declared as ordinary UINT16 cannot participate
in an arithmetic reduction. FP8 arithmetic needs the optional package.

The planner groups inputs by reduction, overflow policy and published
scalar format. Copy-only operations use a common byte representation
and preserve all scalar encodings. Within each family the planner
visits ranks in order, then field names in ASCII order, then logical
C-order elements of the owner's box. A bucket can end midway through
a box. Every element fits in one bucket and each owner contributes a
single contiguous interval, possibly empty. `BucketLimits` caps dense
data bytes, total buckets and slice descriptors. Native packets and
scratch can be larger due to widened arithmetic.

Run all workers in a matching order with a dedicated session. Use
`plan.input(rank).bind()` for an absent input. An absent output has
no fields and needs no lease. Each transaction agrees on its complete
geometry and reduction parameters, captures an immutable input,
executes serial buckets and uploads fresh results before the final
readiness barrier. Local array budget checks cover decoded arrays,
private output arrays, dense inputs and outputs and transient tensor
slices. Additional board, image and native program limits still apply.

A broadcast plan's `compare` accepts a full replica on every rank,
using the **output** layout. It compares every byte with the root's
replica, reporting a byte count per differing rank and the logical
coordinate and byte of the first discrepancy in bucket order. Every
worker receives the same list. Call `check()` on the returned
`Comparison` to raise `Diverged` locally. A mismatch is an observed
data result and leaves a successfully completed session usable.

### Schedule selection

`plan.predict(topology, options)` compiles and verifies each distinct
native data request. It records endpoint traffic, peak workspace,
manifest and packet sizes. `forecast.cache()` simulates the group's
manifest LRU starting empty. `forecast.check(receipt)` compares
measured native payloads, transfer counts and combined element counts
per data call. Equal counts alone cannot validate tensor contents.

`choose` evaluates up to 64 explicit combinations of bucket byte cap
and algorithm. A trial's estimated time is the sum of topology model
costs and a caller-supplied per-bucket launch cost. Control rounds,
packing, filesystem work and board transfers are outside that model.
The planner uses the lowest estimated time among candidates within
the native workspace, packet and agreement limits. It breaks ties by
peak endpoint workspace, payload bytes, number of data calls and input
order. Construct a group with the selected options and matching
topology. Check live board, signature and array budgets separately.

Use the configured environment from the managed tensor example. The
tests share its private-board and process helpers. Optional low
precision tests run when `ml_dtypes` is available.

```sh
PYTHONPATH="$SRC/tests/ccl/managed:$PYTHONPATH" \
  python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/replicated" -v
```

## Synchronous sharded optimizers

To change active workers or rebalance owner slots during live
training, see [tensor and optimizer handoff](b2_distributed_elastic.md).
After a complete worker shutdown, [direct sharded checkpoints](b2_distributed_checkpoint.md)
can restore the slots in a different process group from one shared
local directory, with a new rank count or partition.
The [next-item ranker](b2_distributed_ranker.md) combines owner-side
training, held-out evaluation and online queries across such a restart.
Use [rankbench](b2_distributed_rankbench.md) to launch local workers,
compare checkpoint and prediction bits and measure socket traffic.
[Rankplan](b2_distributed_rankplan.md) uses the scheduled histories
to select row intervals under rank-specific capacities and rates.

The [training package](../../sw/ccl/python/aigpu_ccl/training/__init__.py)
keeps FP32 master weights, moments and accumulation buffers at the
owners in a managed placement. A worker holds a full model replica
for its local forward and backward pass. Each successful call
returns fresh sealed software-board allocations. The caller may
retain an earlier state to retry or branch. This host implementation
uses NumPy for update arithmetic and native CCL on private local
sockets for transport and reductions. A software-board allocation
is host-backed. No physical PCIe device or inter-host service is
involved.

The following step averages gradients from two independent workers.
Worker zero owns two rows and worker one owns the last row. The
optimizer preserves an FP32 master behind an FP16 model replica.

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np
import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.training as tr
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
model = m.Placement({"w": m.Field.balanced((3, 2), "float16", 2)})
optimizer = tr.Optimizer(model, tr.Parameters(tr.SGD(momentum=.9), rate=.125),
                         scale=tr.Scale(8, 1, 64, 100))


def train(session):
    with session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            local = model.local(group.rank)
            values = local.extract({"w": np.ones((3, 2), np.float16)})
            with local.upload(lease, values) as shard:
                with optimizer.initialize(group, shard, lease) as first:
                    grad = np.full((3, 2), 1 + 2 * group.rank, np.float32)
                    raw = {"w": grad * first.clock.scale}
                    with optimizer.gradient(group.rank).upload(lease, raw) as gradients:
                        with optimizer.step(group, first.state, gradients, lease) as second:
                            assert second.clock.updates == 1
                            return second.weights.arrays()["w"]


with ThreadPoolExecutor(2) as workers:
    for data in workers.map(train, c.Session.local(2, epoch=54)):
        np.testing.assert_array_equal(data, np.full((3, 2), .75, np.float16))
```

### Numerical and ownership contracts

* Initialize from one assigned shard per worker. The model may use
  FP32, FP16, BF16 or either CCL FP8 format. BF16 can use raw uint16
  bits. FP8 needs `ml_dtypes`. A scalar or an empty owner participates
  in the same protocol. All gradients are dense, full-model FP32
  tensors. Scale them by the current loss scale before submission.
* The update computes an equally weighted rank mean by bucketed
  reduce-scatter. Accumulation stores an online mean of the accepted
  microbatches. Each mean rounds to FP32. The caller is responsible
  for any sample-count weighting before submission. At a complete
  window each owner sums its contribution to the squared norm in
  FP64. Workers exchange these partials and apply a common clipping
  multiplier before decay and moment updates.
* Pass one `Parameters` value or a complete name-to-rule map. SGD
  supports coupled or decoupled decay, momentum with first-step
  initialization, dampening and Nesterov. AdamW optionally uses an
  AMSGrad maximum. LAMB applies the ratio of the global tensor norm
  to the norm of its bias-corrected direction including decay. Lion
  uses separate coefficients for its sign and stored velocity.
  AdamW, Lion and decoupled SGD scale the old master by
  `1 - learning_rate * decay` before subtracting the scaled direction.
  This preserves the direction even when decay removes a large
  old master entirely.
  Ordinary arithmetic is FP64. Proposed moments round to FP32 before
  use in the update. The master rounds once to FP32, then native CCL
  converts it to the model type with overflow rejection. Optional
  EMA starts at the initial weights and blends each accepted master
  with the prior average. Use `evaluate(average=True)` to gather it.
* A nonfinite gradient, unrepresentable moment, master or model
  triggers a shared skip decision. The observation lists the first
  veto on each affected worker at the failing phase. A skip clears
  the whole pending window and growth counter and halves the scale
  down to the configured minimum. Masters and moments are unchanged.
  The learning-rate schedule and scale growth count only completed
  successful updates. Numeric skips still return a new state and
  a full replica. Input schema, allocation, version and transport
  failures abort the session. A nonfinite initial model is an error.
* A `Step` owns both its `state` and `weights`. Use `retain()` on
  either before closing the step to extend its lifetime. Inspect
  owner-local state with `state.inspect()`, which returns independent
  NumPy arrays. The `storage(rank)` query exposes new board storage
  and logical array admission charges. Live prior outputs, inputs,
  site-specific packing, image capture, native programs and packet
  buffers need additional space. Timeouts apply to individual
  collective calls. Reserve each group for one ordered training loop.

### Save and resume

All workers call `optimizer.save(group, state, expected=tip, ...)`.
Only the selected root supplies `store` and a scratch lease. Each
worker presents the same policy, counters and distributed content
identifier. This check catches accidental mixing of snapshots from
different branches at the same step. It assumes trusted participants.
The managed checkpoint packs the full masters, moments, optional EMA,
partial mean, clock and policy in one revision. Its publication and
lost acknowledgement rules apply unchanged.

Call `optimizer.restore(group, lease, revision=..., ...)` with a store
only at the selected root. The worker count, leader, bucket width and
ownership boxes may change. The definition of every model field and
its optimizer and scaling rules must match exactly. The returned
step includes the selected revision and combines load and replica
traffic in one receipt. The restored FP32 slots retain their exact
bits. Future floating reductions can differ in rounding after a
topology change. This checkpoint covers optimizer state. Preserve
the application's own data cursor and randomness separately.

The tests include an actual restart of a least-squares training job
from three subprocesses to two, with a saved partial accumulation
window. They compare final parameters with an independent dense fit
and exercise numerical skips, version fences and acknowledgement
loss. Use the environment from the managed example.

```sh
for suite in managed training; do
  PYTHONPATH="$SRC/tests/ccl/managed:$PYTHONPATH" \
    python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/$suite" -v
done
```

## Row-sharded embeddings

The [embedding package](../../sw/ccl/python/aigpu_ccl/embedding/__init__.py)
supports a two-dimensional managed table. Each worker owns a whole
row interval, possibly empty. Intervals can be uneven or permuted.
The table may use FP32, FP16, BF16, E4M3FN or E5M2 with the same
optional datatype requirements as the sharded optimizer.

This example routes a repeated lookup across two local workers. Each
source requests the same three active positions. The owners receive
one request for each distinct ID on each source.

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np
import aigpu_ccl as c
import aigpu_ccl.embedding as e
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
table = e.Table.split([3, 1], 2, dtype="float16")
lookup = e.Embedding(table, pool="sum", padding=0)
matrix = np.arange(8, dtype=np.float16).reshape(4, 2)


def worker(session):
    with session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            local = table.local(group.rank)
            data = local.extract({table.name: matrix})
            with local.upload(lease, data) as source:
                result = lookup.lookup(group, source, np.array([0, 1, 3, 3]),
                                       offsets=np.array([0, 2, 4]))
            np.testing.assert_array_equal(result.output, [[2, 3], [12, 14]])
            assert result.work.distinct == 2
            gradient = result.backward(np.ones_like(result.output)).gradient
            return gradient.ids, gradient.values


with ThreadPoolExecutor(2) as workers:
    left, right = workers.map(worker, c.Session.local(2, epoch=55))
    np.testing.assert_array_equal(left[0], [1])
    np.testing.assert_array_equal(left[1], [[2, 2]])
    np.testing.assert_array_equal(right[0], [3])
    np.testing.assert_array_equal(right[1], [[4, 4]])
```

### Indexing and pooling

Pass plain C-contiguous signed or unsigned 32- or 64-bit integer
arrays. Row IDs must fall in the table. Padding denotes a valid ID
whose occurrences yield zero and never contribute to table reads,
bag lengths or gradients. An unpooled lookup appends the feature
width to the index shape. A scalar ID yields a vector. Pooled lookup
requires a flat vector and nondecreasing offsets starting at zero and
ending at the number of positions. Empty batches and bags are valid.
Pooling emits one row per bag. Sum and mean skip padding and produce
zeros for an empty bag. Max uses the first active occurrence for a
tie in each feature, again producing zero for an empty bag.

For `weighted=True`, supply finite FP32 weights of the same shape as
the IDs. This multiplies each plain lookup or contribution to sum
pooling by its sample weight. The backward result also reports the
local sample-weight derivatives, including derivatives at a weight
of zero. The output and its upstream are FP32.

### Communication and transpose

The request path deduplicates each local ID, exchanges destination
counts and then sends ID and occurrence count pairs through native
all-to-all. Each owner coalesces requests from all workers, reads
contiguous logical runs from a single typed snapshot and returns
FP32 rows with the transposed count matrix. These are sparse host
reads from a complete native snapshot. Image capture still covers
the backing allocations. Only accessed numeric values must be
finite. Signed strides and gaps remain valid. Views of a row are
logical coordinates, including where the storage aliases.

The tape owns private routing and saved values and borrows its
original CCL group. Each backward call checks the original lookup
sequence and optional shared application context. Do not mutate
inputs until the call returns. Subsequent writes to the source
table, indices, sample weights or output do not change the transpose.
Use matching collective order on every worker. A malformed input,
overflow or transport failure aborts the session.

Table gradients for repeated occurrences accumulate in token order
on a source, then rank order at the owner. The return path sends both
terms of a compensated binary64 partial per component. Publish one
FP32 gradient per accessed row with exact global occurrence counts.
Use `frequency=True` to divide by those counts and `average=True` to
divide by group size. The options compose and affect only the table
gradient. Counts include zero-weight occurrences and max losers.

`RowGradient` stores sorted global IDs and exposes local offsets.
Its `combine` method takes pre-scaled sparse results on the same
owner. When averaging, missing rows contribute zero. `dense()`
expands only the local table interval under an explicit byte limit.
`work` records the source and owner cardinalities, owner read bytes
and logical array admission charges. Its traffic counts include self
transfers. Inspect the receipt for actual transport traffic. Native
packet, typed snapshot, tensor span and software-board limits apply
separately.

```sh
PYTHONPATH="$SRC/tests/ccl/managed:$PYTHONPATH" \
  python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/embedding" -v
```

## Sparse training on table owners

`aigpu_ccl.sparse.Optimizer` combines the lookup and transpose above
with a row update on the same owners. Use it with the distributed
CCL library and the managed software board. Each rank holds a sealed
local model for lookups, FP32 masters and optimizer slots, and two
uint64 vectors. `visits` counts the successful updates of each row.
`last` gives the one-based global update number at which that row
was last updated. Both start at zero. Rank zero also holds the small
policy and step record. During training the complete table never
needs to be gathered on a worker.

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as e
import aigpu_ccl.sparse as s
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
table = e.Table.split((2, 2), 3, dtype="float16")
plan = s.Optimizer(table, s.Policy(s.SGD(), rate=.25), padding=0)


def worker(session):
    with session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            local = table.local(group.rank)
            data = {table.name: np.zeros((2, 3), dtype="f2")}
            with local.upload(lease, data) as source:
                history = plan.initialize(group, source, lease)
            with history:
                ids = np.array([0, 1, 3, 3])
                lookup = plan.lookup(group, history.state, ids)
                seed = np.ones_like(lookup.output)
                with plan.step(group, history.state, lookup, seed, lease) as trained:
                    assert trained.observation.touched == 2
                    assert trained.observation.occurrences == 6
                    return trained.state.inspect()["master"]


with ThreadPoolExecutor(2) as workers:
    left, right = workers.map(worker, c.Session.local(2, epoch=56))
    np.testing.assert_array_equal(left[1], [-.5] * 3)
    np.testing.assert_array_equal(right[1], [-1.] * 3)
```

### Update semantics

Use a matching lookup and prior state on all ranks. The tape carries
a content identity covering the policy, placement, step and owner
histories. A collective compares the history, the original group,
and the original lookup sequence before using each upstream. These
checks assume trusted peers, immutable internal fields and ordinary
use of the public API.

For `step_many`, supply one to 64 ordered pairs of a lookup or its
tape and a local upstream. All must refer to the same state. Each
lookup may have its own pooling, sample weights and scaling. Sum or
average their FP32 sparse gradients in the supplied order. Average
is the default, with absent rows contributing zero. The sample
weight derivatives in the result correspond directly to the seeds
before optimizer-specific scaling. All nonpadding IDs participating
in any of the lookups are active, including repeated IDs that cancel.
Clip the combined gradient by its global Euclidean norm before
adding any regularizer. Apply exactly one update per active row.

For a fixed FP32 gradient the clipping factor is independent of
owner boundaries. Each owner accumulates the exact sum of FP32
squares in units of 2⁻²⁹⁸. The largest square needs 554 bits. The
table extents are each bounded by 31 bits, so the sum fits a
fixed 80-byte unsigned record even in the worst case. If needed,
split the record over several metadata gathers. Each worker sums
the same integers before a single binary64 rounding and square
root. The owner-local `RowGradient.norm()` uses the same arithmetic.

This replaces the earlier binary64 reduction of already rounded
owner partials. The update protocol version and frame size must
agree across the group. A restored optimizer can use the new code
without changing the stored state schema. Fully reproducing an old
run still requires matching software versions and the original
order of floating-point input contributions.

* SGD uses the first visit of each row to initialize its velocity.
  Choose coupled or decoupled decay. Nesterov requires momentum.
* AdamW corrects its moments using row visits, with an optional
  uncorrected running second-moment maximum. Lion uses the sign of
  the first momentum blend and stores the second blend.
* AdaGrad adds the squared gradient to a per-coordinate accumulator
  or its mean across features to one scalar per row. Divide by the
  square root of the accumulated value plus epsilon. AdaGrad, Lion
  and AdamW use decoupled weight decay.
* FTRL-Proximal starts from a zero model and uses a fixed positive
  learning rate, positive beta and its own L1 and L2 penalties.
  It accumulates squared gradients and subtracts the weight times
  the change in the square root divided by the learning rate from
  the running sum of gradients. Soft-threshold this linear term at
  L1, negate and divide by `(beta + sqrt(accumulator))/rate + L2`.

The global successful step indexes the optional training schedule.
After the update, an optional per-row norm limit projects the new
master before FP32 rounding. FTRL excludes projection and scheduling.
Owner arithmetic uses binary64 working values and rounds moments to
FP32 before using them in the update. Retain the master independently
of any subsequent rounding to the model type. No state changes for
an inactive row, including its moments and weight decay.

### Recovery and storage

Global emptiness returns an `empty` step. An unrepresentable proposed
moment, master or model returns a coordinated `skipped` step with all
vetoing owners and their failed stages. Both outcomes retain the
previous state, including its update number. A well-formed retry can
reuse its tape. Nonfinite upstreams, transpose or combination overflow,
stale history, allocation errors and protocol failures abort the
session. No previous state is modified. Keep the previous result open
until every participating rank reports success.

Sparse traffic and arithmetic still require complete owner-local
copies for publication. `storage(rank)` reports the host working
charge and the two output allocations. Additional host charges apply
for the tapes, their sparse gradients, sample derivatives and
`proposal(touched)`. These logical array limits exclude Python object
overhead and internal library buffers. `state.model()` returns an
independently retained sealed shard. `state.inspect()` returns local
copies of masters, histories and moments.

Use `save` and `restore` with the managed checkpoint protocol above.
The leader assembles a full portable checkpoint. Store the masters,
slots and control record and regenerate the narrower model on load.
Restoring may change the rank count and ownership map. It requires
the original table name, precision, shape, padding and optimizer
policy. Check finite fields, moment bounds, dormant rows, padding
and consistency of the visit and step counters before publication.
These checks cannot reconstruct all past gradients. Use a trusted
store. Lost leader acknowledgement has the same publication
semantics as other managed checkpoints.

The test suite trains tied embeddings with row ownership split across
three private processes, saves a checkpoint, resumes with two new
processes under permuted ownership and compares all rows to a dense
reference. Run it with the library paths from the preceding examples.

```sh
PYTHONPATH="$SRC/tests/ccl/managed:$PYTHONPATH" \
  python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/sparse" -v
```

## Exhaustive distributed retrieval

`aigpu_ccl.retrieval.Index` searches a row-sharded table or a sparse
optimizer state. It stores a plan and no cached row values. Search
and training are synchronous group operations. Each query is one row
of a plain, contiguous, finite FP32 matrix. Ranks may issue different
numbers of queries, including zero. Use the optional
[distributed scorer](b2_distributed_scorer.md) to run the owner
selection in C++ or on RV64 SimX, to verify candidate bytes against
Python or to negotiate a bounded working batch across all ranks.
The [owner scan API](b2_distributed_owner.md) can also score one
partition directly, including [compact queries and tables](b2_distributed_owner_typed.md).

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as e
import aigpu_ccl.retrieval as r
import aigpu_ccl.sparse as s
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
table = e.Table.balanced(4, 2, 2)
plan = s.Optimizer(table, s.Policy(s.AdaGrad(), rate=.1))
search = r.Index(table, k=2)
data = np.array([[0, 0], [2, 1], [1, 1], [0, 2]], dtype="f4")


def worker(session):
    with session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            local = table.local(group.rank)
            with local.upload(lease, local.extract({table.name: data})) as shard:
                initial = plan.initialize(group, shard, lease)
            with initial:
                query = np.array([[1, 0]], dtype="f4")
                best = search.evaluate(group, initial.state, query)
                np.testing.assert_array_equal(best.matches.ids, [[1, 2]])
                example = search.train(group, initial.state, query, np.array([2]))
                np.testing.assert_array_equal(example.matches.ids, [[1, 0]])
                with plan.step(group, initial.state, *example.pair, lease) as result:
                    assert result.observation.touched == 3
                    return example.objective.mean


with ThreadPoolExecutor(2) as workers:
    losses = list(workers.map(worker, c.Session.local(2, epoch=57)))
    np.testing.assert_allclose(losses, np.log(1 + np.exp(1) + np.exp(-1)))
```

### Search and admission

Use `search` for a managed shard and optional version guards or
`evaluate` for a sealed sparse state. The latter checks the table,
padding and state identity. Supply an exclusion list as a pair
`(offsets, ids)` with integer vectors. As in pooled lookup, include
a final offset. Repeated exclusions are allowed. Table padding never
enters the ranking. In ordinary shard mode the optional shared
context acts as an application-defined table version.

After count agreement, native all-gathers distribute query vectors
and sorted, deduplicated exclusions to the owners. Each participating
owner takes one coherent snapshot of its table shard, decodes rows
in bounded blocks and keeps a heap per query. All values in scanned
blocks must be finite, including those in excluded rows. Scores are
binary64 dot products, cosine similarities or negative squared L2
distances. The cosine involving a zero vector is zero. Rank larger
scores first, breaking equal-score ties by smaller global ID.
`block_rows` controls the decoded tile size independently on each
owner. The physical snapshot still covers the complete shard.

Each owner contributes at most `k` candidates per query. A candidate
outside that local prefix already has at least k better candidates
in its own shard. It therefore cannot enter the global prefix.
Native all-to-all returns just those owner prefixes to each query
source. The receiver checks counts, owner intervals, ordering,
exclusions and sentinels before merging. Results use int64 IDs,
binary64 scores and per-query lengths. Missing suffix positions
contain -1 and negative infinity. `packed()` removes the sentinels.
`ranks(targets)` returns one-based positions or zero for misses.

`Limits` bounds total queries, exclusions and the conservative number
of query by row by feature products on each owner. The exclusion
limit also applies locally before deduplication, including training
targets. The managed host budget covers query arrays, exclusion
buffers, the decoded tile, candidate storage and replies. Tensor
transfer, snapshot and transport limits apply separately. Work
counts include self transfers. The receipt records actual transport
statistics. The default uses exhaustive Python scoring over
managed snapshots and real local CCL sessions.

### Hard-negative training

For dot products, `train` takes one nonpadding positive row ID per
query. Search excludes that target and any explicit exclusions.
A ragged lookup then fetches the target and the returned negatives
from the same sealed model. Each local loss is the log of one plus
the sum over negatives of
`exp((query · (negative − positive) + margin) / temperature)`.
Form the difference with a compensated sum of signed products
and evaluate the normalizer with a shifted exponential. This
preserves weak negatives and cancels large common features.
The reported mean and both pullbacks use the total query count
across all ranks. A globally empty batch has mean zero. A query
with no eligible negatives contributes zero loss and still accesses
its positive row.

Keep the mined set fixed during differentiation. The result exposes
FP32 query derivatives and a tape with the corresponding FP32 row
seeds. `pair` is ready for the sparse optimizer. For a learned query
encoder use `objective.queries` as its upstream. Do not apply a
second rank average to gradients already normalized this way. A
malformed query, incompatible history, exceeded budget, overflow
or transport failure aborts the session. The previous state remains
usable on another group.

```sh
PYTHONPATH="$SRC/tests/ccl/managed:$PYTHONPATH" \
  python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/retrieval" -v
```

## Distributed ranking evaluation

`aigpu_ccl.evaluation.Evaluator` runs batched exhaustive retrieval
on one table generation and collects ranking quality and catalog
exposure. Every participant receives the global report, including
ranks with no queries or no owned rows. There is no coordinator
that needs a complete table or the whole dataset.

```python
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as e
import aigpu_ccl.evaluation as ev
import aigpu_ccl.retrieval as r
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
table = e.Table.balanced(4, 2, 2)
data = np.array([[0, 0], [2, 1], [1, 1], [0, 2]], dtype="f4")
index = r.Index(table, k=2, padding=0)
policy = ev.Policy((1, 2), ("old", "new"))
evaluate = ev.Evaluator(index, policy, capacity=1)


def worker(session):
    with session, c.Group(session) as group:
        with runtime.mock() as board, board.open() as file, file.reserve() as lease:
            local = table.local(group.rank)
            rows = local.extract({table.name: data})
            with local.upload(lease, rows) as shard:
                queries = np.array([[1, 0]], dtype="f4")
                labels = ev.Judgments.single(np.array([group.rank + 1]),
                                             cohorts=np.array([group.rank]))
                return evaluate.run(group, shard, queries, labels, context=b"epoch 1")


with ThreadPoolExecutor(2) as workers:
    left, right = workers.map(worker, c.Session.local(2, epoch=62))
    assert left.report.json() == right.report.json()
    assert left.report[1].hit_rate == .5
    assert left.report[2].reciprocal_rank == .75
    assert right.report.cohort("new")[2].recall == 1
    assert right.report[2].catalog.coverage == 2 / 3
    assert len(left.rounds) == 2
```

### Query batches and sources

Each rank supplies a contiguous FP32 matrix of local queries,
`Judgments` and optional retrieval exclusions. Keep the query and
exclusion buffers stable until the call returns. A managed shard is
frozen once across every batch on that rank. Live versions guard
local capture. Agree on a common generation through the optional
context if concurrent writers can replace the model. This requires
application coordination across workers. For a sealed sparse state
the call instead checks its complete identity and refuses context
or versions overrides. A failed participant aborts the session.

After the settings exchange the ranks gather the three local
record counts. The schedule visits ranks in round-robin order,
skipping exhausted sources. A window contains at most `capacity`
global queries. Every worker enters every window, including those
with zero local queries. Local slices remain contiguous and in
original order. A globally empty dataset returns an empty report
with zero scores, after agreement and a snapshot on every rank.
The default discards rankings after each batch. With `keep=True`
the result includes immutable local matches at the full index depth.

### Judgments, cutoffs and quality

Pass the offsets vector including a terminal sentinel and a flat
row ID vector to `Judgments`. Integer vectors use plain contiguous
32- or 64-bit NumPy arrays. Duplicate judgments within one query
are ambiguous and rejected, as are judgments for padding. Grades
default to one, with zero treated as irrelevant. Optional weights
default to one per query. Use plain contiguous FP32 or FP64 vectors
for grades in [0, 50] and weights in [0, 10¹²]. The smallest admitted
positive value is 10⁻³⁰. Judgments copy, sort and seal their arrays.
For named cohorts, supply a zero-based cohort ID per query. Every
query belongs to exactly one named cohort as well as the aggregate
`all`. The aggregate is also available without cohort IDs.

Choose up to 32 strictly increasing cutoffs through the depth of
the index. The default evaluates the deepest rank. By default a
positive judgment excluded from retrieval raises an error.
`filtered="drop"` removes these rows before scoring and reports
their number. `filtered="retain"` keeps them as unreachable
positives. Queries with no remaining positive labels can be
skipped, included with all scores zero or rejected, using
`empty="skip"`, `"zero"` or `"error"` respectively.

For cutoff k and R positive labels, measure these scores per
contributing query and report their query-weighted means.

* Hit rate is the fraction with a positive in the first k. Reciprocal
  rank uses the first positive position, counting from one. Misses
  contribute zero.
* Average precision sums the precision at each hit and divides by
  min(k, R). NDCG uses linear grades or gains of 2^grade − 1 and
  divides by the ideal discounted gain at the same depth. Discount
  position j by 1 / log₂(j + 1).
* Precision divides hits by k and available precision divides by
  actual returned count. Recall divides hits by R. F1 divides twice
  the hits by k + R.

Zero-weight queries never enter quality counts or means. Micro
precision, recall and F1 pool unweighted hits, available slots and
positives from contributing queries. Zero denominators give zero.
A final native all-gather combines sufficient statistics in fixed
rank order. The JSON export includes policy, primary counts and
derived scores, omitting rank-local query vectors and identifiers.

### Catalog exposure and limits

Exposure includes every returned position up to the requested
cutoff, even for skipped or zero-weight queries. For each batch,
sources coalesce impressions by item, cohort and first applicable
cutoff. A 16-byte record carries those three indices and a count.
An all-to-all delivers these records to the corresponding table
owners. An item belongs to exactly one owner. Prefix sums over
owner-local histograms yield distinct item counts without adding
overlapping cohort counts or replicating an entire catalog.

With nᵢ impressions of item i and N total positions, report catalog
coverage against all nonpadding rows, top share max(nᵢ)/N,
concentration Σ(nᵢ/N)², natural-log entropy and effective item count
exp(entropy). These are zero for no exposure. Counts are exact and
the nonlinear moments are binary64 approximations. The aggregate
checks owner totals against the independently counted returned
positions at every cutoff.

Each item's squared count is accumulated as an integer. The
binary64 term nᵢ log(nᵢ) is accumulated in units of 2⁻⁵². Every
nonzero term is at least one, so this conversion loses no bits.
The dataset admits at most 2³⁴ positions and 2²² hits per item.
The larger sum needs at most 90 bits, transported as two 46-bit
limbs per moment. With at most 128 owners, a limb sum is exactly
representable in binary64. This keeps the final rounding of the
catalog moments independent of owner splits. The dataset header
identifies this wire format. All participants must agree on it.
Query-weighted means still depend on their reduction order.

`Resources` limits the full dataset, number of rounds, positions,
per-owner coordinate products and sparse histogram entries. Each
distinct item in the aggregate and in each observed cohort costs
one such entry. Per-batch retrieval limits still apply. The managed
array budget covers logical inputs, retained matches, query scratch,
histogram estimates and traffic staging. It is separate from the
process memory limit and the native transfer and snapshot budgets.
Each result carries the actual CCL receipt alongside per-window
logical work and payload sizes. Evaluation uses the index's selected
scorer over managed software-board snapshots and local AF_UNIX sessions.

```sh
PYTHONPATH="$SRC/tests/ccl/managed:$PYTHONPATH" \
  python3 -B -W error -X faulthandler -m unittest discover -s "$SRC/tests/ccl/evaluation" -v
```
