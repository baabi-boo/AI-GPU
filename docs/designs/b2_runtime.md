# B2 command and buffer runtime

The [C++17 interface](../../sw/runtime_b2/include/aigpu/runtime.hpp) provides
an opt-in host dispatch domain for experiments with the B2 software stack.
The [library](../../sw/runtime_b2/Makefile) builds separately in an
out-of-tree checkout. Existing installed runtime and Python APIs are unchanged.
The base context executes explicit host work. It cannot establish device
execution, physical isolation, hardware timing or multi-GPU support.

## Build and run

From a fresh build directory, with `SRC` set to the source root and
`TOOLS` to the v3.0.2 tool directory, run

```sh
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal --tooldir="$TOOLS"
make -j1 -C tests/runtime_b2 run
make -j1 -C tests/runtime_b2 SANITIZE=address,undefined run
make -j1 -C tests/runtime_b2 SANITIZE=thread run
```

The Linux host suites require GNU Make, a C++17 compiler, pthreads,
Python 3 and GNU `timeout`. The sanitizer targets also require the
corresponding compiler runtimes. These suites run entirely on the host.
To embed the unsanitized static archive, use
`-I"$SRC/sw/runtime_b2/include"` and link
`sw/runtime_b2/obj/release/libaigpu_b2.a -pthread` from the build root.

```cpp
#include <aigpu/runtime.hpp>

using namespace aigpu::b2;

std::vector<std::uint8_t> example() {
  Context context;
  auto producer = context.stream();
  auto consumer = context.stream(Priority::high);
  auto samples = context.allocate(16);
  producer.fill(samples, 3);
  auto twice = producer.submit(Command::host("double", {{samples, Mode::read_write}},
                                              [](Arguments& args) {
    auto* bytes = args.write(0);
    for (std::size_t i = 0; i < args.size(0); ++i) {
      bytes[i] *= 2;
    }
  }));
  consumer.wait(twice);
  return consumer.download(samples).get();
}
```

## Ordering and ownership

Each context has a fixed worker count, a queue of unfinished commands and a
slab pool. Streams are FIFO. A ticket names one admission for its entire
lifetime. Recording an event inserts a marker, advances its generation and
returns an immutable ticket. Waiting snapshots the current generation.
Recording again cannot change an existing wait. Dependencies must name
previously admitted work in the same context. An event binds to its first
successful context.

When simultaneous submissions touch overlapping bytes and at least one is a
write, the later admission waits for the earlier one. Disjoint writes and
multiple readers can run concurrently. This extra ordering protects memory
only. To propagate a producer failure to a consumer, use a common stream,
an explicit wait, or a dependency in `Stream::submit`. For example, a
download on another stream without an explicit wait can see the previous
committed bytes after a failed upload. Conflicting arguments in one command
are rejected. Describe an in-place operation with one `Mode::read_write` use.

Ready commands of equal priority dispatch in admission order. Each 32
subsequent dispatches raises the effective priority of a waiting command by
one level up to high. This does not make a blocked dependency ready. Capacity
counts running and waiting commands. The dependency budget counts all
unfinished commands' edges, including stream order, explicit dependencies and
byte conflicts. Admission over either limit throws `Error(Code::queue_full)`
without publishing a partial batch. An explicit and a memory dependency can
refer to the same predecessor.

A buffer view retains its allocation. Allocations are zeroed on acquisition
and reserved in multiples of 256 bytes. The pool selects the smallest
available contiguous span and merges adjacent spans on release. The memory
limit applies to reserved slab bytes. Fragmentation can prevent a contiguous
allocation even with sufficient total free bytes. Idle slabs are cached up
to the configured limit and reclaimed under pressure or by `Context::trim`.
`Stream::retire` closes admission to every view of an allocation immediately.
Already accepted users drain before its memory returns to the pool, even
when the retiring stream inherited an error. Retiring an interior view or
reusing a stale handle is an error.

## Host task contract

Upload commands snapshot host bytes at construction. Readback owns the
download destination. The caller supplies valid, readable host ranges to
the constructors. A callback receives private byte arrays for its declared
arguments. Read and read-write arguments start with a copy of committed
bytes. Write-only arguments start at zero. The runtime checks indices and
access modes before returning pointers. Pointers expire on callback return.
Callers must respect their extents, use byte copies for unaligned scalars,
and keep callback captures valid for every replay.

The staging limit bounds total argument bytes per executing command. It
excludes the pool, user-owned objects, snapshots embedded in commands,
readback storage and allocations made by callbacks. Memory use scales with
the number of workers. The scheduler publishes modified ranges only after
the callback returns successfully. A thrown exception discards all staged
writes by that command. Side effects outside the declared ranges are the
caller's responsibility.

## Completion and diagnostics

Immediate validation failures raise `Error`. Host allocation and thread
creation can also raise standard library exceptions. An accepted command
has a ticket. `query` returns `pending` until completion. A timed-out wait
leaves ownership and execution unchanged. Cancellation succeeds only
before dispatch and still honors dependency order. Retirement cannot be
cancelled. A failed predecessor skips ordinary dependent work and preserves
the original job and cause. This remains sticky until `Stream::reset` on
a drained stream. Previously issued tickets retain their original results.

Stream synchronization waits on a snapshot of its tail. Context
synchronization waits only for currently outstanding work and can miss
previously completed errors. Inspect command tickets for full results.
A runtime worker receives `would_deadlock` on a blocking runtime wait or
on explicit context close. An uncaught worker exception carrying a waiter-only
status or an unknown status becomes a terminal `callback_failed` result.
Callbacks must terminate and cannot rely on waiting for another callback.
Explicit close stops admission and joins all
workers. If the last context owner is destroyed from a worker callback,
the workers retain the scheduler and complete the drain independently.

An optional bounded trace ring retains completed command profiles in
completion order. `take_traces` drains the ring. Its skipped and cancelled
entries have no start timestamp, except for required cleanup on a failed
stream. Byte counts describe declared ranges. All timestamps use the host
steady clock. The ring counts overwritten entries in `QueueStats`.

## Graphs and capture

The [graph API](../../sw/runtime_b2/include/aigpu/graph.hpp) accepts
ordinary commands, including uploads whose source bytes have already
been copied. Each node owns a stable index in its originating graph.
A single caller edits a graph, adding or removing dependencies before
calling `instantiate`. Empty graphs, duplicate edges, dependency cycles,
mixed buffer contexts and retired allocations fail validation. The
builder permits at most 4,096 nodes, 65,536 total arguments and
1,048,576 declared edges. The compiled edge count has the same limit.

The default policy rejects unordered overlapping ranges involving a
writer. `HazardPolicy::infer` inserts edges in topological order, choosing
the lowest available node index first. Inferred edges propagate errors.
The planner removes transitive dependencies unless requested to retain
declared edges. The scheduler checks conflicts with other outstanding
work at admission. It relies on the checked plan for internal ordering.

`Executable::info` exposes the compiled predecessor lists, the number
of distinct ordinary buffer bytes touched, required queue slots and the longest paths
assuming unit cost per node. `dot` renders the same plan with dashed
inferred edges and heavier outlines on critical nodes. A launch is one
stream operation. Roots inherit the stream tail and explicit waits,
independent branches may execute concurrently, and all sinks join at the
new tail. A graph with more than one sink requires an extra marker and one
edge per sink. These extra edges, inherited waits and external conflicts
count toward the scheduler's dependency budget in addition to the compiled
node edges. Admission succeeds or fails as a unit. Publication is per
command. A failed branch does not roll back independent writes.

An executable shares updates with copies. Use `fork` for a separate
update history. Each `update` names the current generation and a batch of
distinct node replacements. The planner revalidates the complete plan
and preserves command kinds, argument counts, access modes, byte extents,
buffer contexts and execution topology. A stale generation yields
`Code::busy`. A failed update leaves the current generation intact.
Each running graph retains its own generation, index map and tickets.
New submissions use a snapshot, so host functions must tolerate concurrent
replay. `cancel_pending` requests cancellation for all unclaimed graph
nodes. Its count excludes the implicit completion marker.

```cpp
#include <aigpu/graph.hpp>

using namespace aigpu::b2;

std::vector<std::uint8_t> captured() {
  Context context;
  auto primary = context.stream();
  auto auxiliary = context.stream();
  auto input = context.allocate(1024);
  auto output = context.allocate(1024);
  Capture capture(primary);
  auto fill = capture.submit(primary, Command::fill(input, 3));
  capture.wait(auxiliary, fill);
  auto copy = capture.submit(auxiliary, Command::copy(output, input));
  capture.wait(primary, copy);
  auto graph = capture.finish().instantiate();
  graph.launch(primary);
  graph.update(1, {{fill, Command::fill(input, 5)}});
  graph.launch(primary);
  return primary.download(output).get();
}
```

Capture is explicit. Direct stream operations continue executing normally.
Only the creating thread can add commands, record marker nodes, wait on
nodes, synchronize participating branches with a barrier or finish a
capture. All streams must belong to the same context and every branch must
join at the origin. A missing join leaves the recording open for correction.
Destroying or aborting a capture submits no work.

## Tensor transfers

A [TensorView](../../sw/runtime_b2/include/aigpu/tensor.hpp) names an
element size, one to eight nonempty axes, signed byte strides and an
origin in a buffer. Its `storage()` shrinks to the smallest interval
covering every element. The origin and coordinate offsets are relative
to that interval. View construction checks the full envelope including
negative strides. `contiguous()` requires row-major order. `dense()`
also accepts physical permutations and reversals without gaps.

Slicing, permutation, singleton broadcasting and sliding windows
preserve the original data. The following command packs the overlapping
three-byte windows from a five-byte input into a nine-byte result.

```cpp
#include <aigpu/tensor.hpp>

using namespace aigpu::b2;

std::vector<std::uint8_t> windows() {
  Context context;
  auto stream = context.stream();
  auto source = context.allocate(5);
  auto packed = context.allocate(9);
  std::uint8_t data[]{1, 2, 3, 4, 5};
  stream.upload(source, data, sizeof(data));
  auto view = TensorView::contiguous(source, 1, {5}).windows(0, 3);
  stream.submit(pack_tensor(packed, view));
  return stream.download(packed).get();
}
```

The writable check orders nontrivial axes by absolute stride and requires
each stride to span the full envelope of the preceding axes. Unproven
layouts remain usable as inputs. Tensor commands snapshot every input
before publishing results, so an in-place transpose is valid. Multiple
output envelopes must be disjoint. The scheduler accounts for the whole
envelope, including gaps whose contents the transfer preserves.
`describe_copy` exposes staging cost and the contiguous block size.

`concatenate` and `split` require partitions covering the entire axis.
`gather` and `scatter` take a packed vector of little-endian signed 32-
or 64-bit indices. If enabled, negative indices count from the end.
Scatter keeps untouched slices and rejects repeated destinations unless
given `keep_first` or `keep_last`. Bad indices fail at execution without
changing the destination. Padding supports constant, edge, circular and
two mirror policies. Symmetric padding repeats the boundary value.
Reflect skips it except on singleton axes.

## Sparse virtual memory

[VirtualSpace](../../sw/runtime_b2/include/aigpu/vmm.hpp) manages a
private numeric address space bound to one context. Its addresses have
meaning only within the runtime. The page size is a power of two of at
least 256 bytes. A reservation occupies a page multiple at a chosen or
first-fit address, with optional guard pages on either side. Reserving
does not consume pool storage. Each reservation has a unique identity
within the space, so reusing an address cannot revive an old view.

Use `allocate` for explicit physical backing, then `map` for one or more
virtual aliases. `commit` allocates zeroed backing when the command runs.
Mapping requires a hole. Protection changes and unmapping require complete
coverage. A mapped page with `Permission::none` retains data. An `edit`
command applies up to 4,096 page-aligned operations in the supplied order,
publishing the new mappings together. A failed edit keeps all previous
mappings. Old backing remains live until publication and may consume
pool capacity while a replacement is being prepared.

```cpp
#include <aigpu/vmm.hpp>

using namespace aigpu::b2;

std::vector<std::uint8_t> aliases() {
  Context context;
  auto stream = context.stream();
  VirtualSpace space(stream);
  auto page = space.options().page_size;
  auto backing = space.allocate(page);
  auto region = space.reserve(2 * page, {page, 1, 1});
  auto first = region.slice(0, page);
  auto mirror = region.slice(page, page);
  auto output = context.allocate(page);
  stream.submit(space.edit({MappingEdit::map(first, backing),
                            MappingEdit::map(mirror, backing, Permission::read)}));
  stream.submit(space.fill(first, 42));
  stream.submit(space.copy(output, mirror));
  stream.submit(space.release(region, ReleaseMode::discard_mappings));
  return stream.download(output).get();
}
```

Virtual data commands resolve all byte ranges at execution. `access`
passes separate staged argument lists for virtual ranges and ordinary
buffers. A writable physical overlap within the virtual arguments is an
error, including two aliases in a single writable range. The built-in
copy permits source and destination overlap through a snapshot. Reads
can run together. A writer or a mapping change orders against the whole
space, since physical aliases may change after admission. In a graph,
use explicit edges or hazard inference for these conflicts.

`inspect` returns a committed snapshot including holes. `take_faults`
drains a bounded ring of address, permission and stale-reservation
failures detected during execution of data commands. Each fault names
the first failing byte, argument and reservation. `release` requires the
full reservation and no remaining mappings unless the caller explicitly
discards them.

## Managed storage

[ManagedBuffer](../../sw/runtime_b2/include/aigpu/managed.hpp) stores
bytes in a private anonymous Linux mapping with a bounded cache in the
context pool. Pages have the same minimum size and alignment rules as
virtual memory. A managed allocation supports up to 1,048,576 pages,
including a final partial page. The resident limit counts full pages
and must be a positive multiple of the page size. The host mapping and
metadata consume memory outside the pool limit.

Prefetch, flush and advice apply to every page intersecting a view.
Prefetch to the pool requires room for every requested page. Prefetch
to backing writes back dirty pages and releases their slots. Flush writes
back without dropping residency. During ordinary accesses the cache
selects pool-preferred pages first, then automatic pages in increasing
offset order, up to capacity. Remaining bytes can be accessed in backing
storage. The last requested page controls forward read-ahead. Backing
preference evicts the affected pages and disallows read-ahead on them.
Eviction favors keeping pool-preferred and read-mostly pages before
considering recency. Pool allocation failure leaves residency unchanged.

All commands touching a managed allocation serialize across streams.
Pass `access` a callback to operate on a staged view at argument zero of
its first list, with ordinary buffers in the second. A callback failure
keeps committed bytes unchanged. Cache residency and access counters
can still change. Graph statistics include staged managed and virtual
bytes in declared traffic and staging costs. Their physical addresses
are excluded from the static distinct-byte count.

The direct host mapping is exclusive across the entire allocation.
Wait for earlier commands before calling `map`. A conflicting host map
or managed operation fails with `busy` when it tries to run. Writable
maps evict cached copies of touched pages after preserving prior bytes.
Edits through the returned pointer are direct and survive closing the
map. End pointer use before closing or destroying the mapping.

## Profiling host work

[Timeline](../../sw/runtime_b2/include/aigpu/profile.hpp) accepts a
nonempty set of completed profiles from one context. It checks job
identity, timestamps, worker assignments, priorities and error origins.
Missing jobs are allowed for partial traces. Per-worker statistics
include only started jobs. Queue and execution latency use started
jobs, while response latency includes all jobs. Percentiles use nearest
rank. Work is the sum of execution durations. Occupied time measures
the union of those intervals. Parallel time measures intervals with
at least two jobs executing. These are host steady-clock nanoseconds.

A completed `GraphRun::profile` reports the longest path weighted by
measured execution duration, per-node slack and the wait attributable
to graph predecessors. Other waits include external dependencies and
scheduling delays. Skipped nodes have zero work. The implicit join
marker contributes to the totals and has no graph node. Run profiles
come from retained tickets even if the context trace ring overflowed.

`Timeline::json` emits `aigpu.b2.host-trace.v1` with a single context,
the clock name `host_steady_ns` and jobs ordered by admission. Worker
zero and start time zero indicate a suppressed command. `label_hex`
preserves the exact non-NUL label bytes, including non-UTF-8 input.
To inspect a live trace with graph branches and a propagated error, run

```sh
tests/runtime_b2/obj/release/test_profile --json > runtime-trace.json
python3 -m json.tool runtime-trace.json
```
