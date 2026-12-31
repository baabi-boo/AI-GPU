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
