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
committed bytes after a failed upload. `Command::host` rejects conflicting
arguments in one command. Describe an in-place callback with one
`Mode::read_write` use. Some built-in operations explicitly snapshot
overlapping inputs, as described below.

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

## Native Vortex2 queues

The optional [native adapter](../../sw/runtime_b2/include/aigpu/native.hpp)
links the C++ host library to the existing Vortex2 dispatcher. Device work
uses the selected backend. The live suite exercises RV64 SimX with the B2
tile profile. This supplies simulated execution evidence only. Device
instructions, driver timing, FPGA execution and RTL equivalence require
separate evidence.

After the RV64 tile configuration above, build the generated headers,
kernel library and matching runtime. The native test also builds device
code from the [grouped WMMA library](b2_kernels.md#warp-matrix-products).

```sh
make -j1 -C hw
make -j1 -C sw/kernel
make -j1 -C sw/runtime stub simx
make -j1 -C tests/runtime_b2/native check-native
```

For a matching prebuilt simulator and kernel in another configured tree,
set `SIMX_BUILD` to that build root and use its libraries read-only.

```sh
make -j1 -C hw
make -j1 -C tests/runtime_b2/native check-native \
  VORTEX_RT_LIB="$SIMX_BUILD/sw/runtime" \
  VORTEX_KN_PATH="$SIMX_BUILD/sw/kernel"
```

To use the native interface from an application, build
`make -j1 -C sw/runtime_b2/native` and add both `sw/runtime_b2/include` and
`sw/runtime/include` from the source tree to the include path. Link, in
order, `sw/runtime_b2/native/obj/release/libaigpu_native.a`,
`sw/runtime_b2/obj/release/libaigpu_b2.a` and
`-L"$SIMX_BUILD/sw/runtime" -lvortex -pthread`. At launch select the
matching runtime via `LD_LIBRARY_PATH` and set `VORTEX_DRIVER=simx`.

```cpp
#include <aigpu/native.hpp>

std::vector<std::uint8_t> round_trip() {
  using namespace aigpu::b2::native;
  auto device = Device::open("simx");
  auto producer = device.queue();
  auto consumer = device.queue();
  auto storage = device.allocate(128);
  Region view(storage.slice(3, 100), {6, 4, 2}, {9, 48});
  std::vector<std::uint8_t> data(view.bytes(), 23);
  auto done = producer.write(view, data.data(), data.size());
  return consumer.read(view, {done}).get();
}
```

### Ownership and dispatch

The process must open the backend through `Device::open` before any raw
dispatcher opens. The explicit driver argument must match
`VORTEX_DRIVER`. The underlying dispatcher caches its first backend.
Changing the driver in a running process is unsupported, even after a
failed attempt. There is one live session per process. All queues,
events, timelines, native buffers, modules and kernel launches retain
that session. Keep its configuration and process environment fixed.

Native handles are borrowed. Keep the wrapper alive during any raw call
and retain wrappers for every outstanding use. Do not release borrowed
handles or signal returned completion events. Raw device work goes
inside `Queue::exclusive`, which drains previously admitted work on all
native queues, excludes new submissions and finishes the supplied queue
on exit. The callback must use that raw queue for its work. Keep host
pointers valid through completion and finish asynchronous accesses before
destroying local arrays. Avoid reentering runtime submission or waiting
for another caller to enter the same device. A host stream can perform
the same operation with staged host arguments via `Bridge::exclusive`.

The native queue snapshots uploads. Each download owns its host memory.
Use `Buffer::slice` for offsets. Rectangles use positive byte pitches and
pack each row densely on the host. Copy requests require equal shape
and disjoint byte envelopes. Fills must contain whole patterns of at
most 64 KiB. The queue bounds unfinished commands and the sum of their
transfer payloads, patterns and parameter bytes. This budget excludes
allocator metadata, CP ring storage and backend-private staging.

An enqueue returns one event with an immutable device-wide submission
number. Operations on a queue are FIFO. Use event wait lists for
cross-queue ordering. The adapter also serializes outstanding launches
across queues because launch programming and console state are shared.
Use explicit waits to propagate producer failures. A command failure
can poison subsequent operations on that queue until `finish()` reports
the error. Reopen a failed session after a backend fault. Timeline
signals monotonically raise a separate counter. Host timeline waits
can time out. Queue dependencies always refer to previously admitted
events.

`Event::wait()` reports errors by exception. `wait_for` and `wait_all`
return false if still pending at the host deadline. The latter uses one
timeout budget for the entire list. `Event::profile()` returns the native
worker's host timestamps and requires a profiling-enabled queue.
`Queue::stats()` counts accepted transfer bytes and launches, including
failed work. The queue reclaims completed staging on its next admission,
statistics query, drain or destruction. `Device::collect()` reclaims
completed payloads across queues.

### Modules and host graph integration

`Image` checks the VMA range, initialized payload and optional VXSYMTAB
footer. Limits default to 256 MiB of file data, 1 GiB of loaded memory
and 65,536 entries. The loader preserves the conventional single-entry
`main` alias, checks entry addresses against the image and verifies the
PC reported by Vortex2 for every kernel. Use trusted programs and a
little-endian host. Image validation cannot establish the generated
instruction set, parameter ABI or memory safety of kernel code.

`Params::copy` snapshots a trivially copyable argument block.
`Params::bind(offset, buffer, mode)` writes an aligned 64-bit device
address and retains the buffer. Use `retain` for indirect references.
Declare all reachable buffers. The runtime cannot discover pointers in
arbitrary bytes or enforce the access mode of a compiled kernel.
`Launch` validates nonempty dimensions, cluster divisibility and
co-resident warp and local-memory capacity. `Geometry::cover` rounds
up the grid. The kernel must check edges. `occupancy` gives resource
bounds, excluding register pressure, actual scheduling and stalls.

A `Batch` submits up to 32 validated launches using one
`vx_enqueue_commands` call. A failure may leave a partial device result.
A `Bridge` lets streams and replayable graphs submit native DMA, batches
and clients. Bridges on a device share one conservative host ordering
domain bound to the same context while any such commands are retained.
Direct queue enqueues require separate caller ordering. Reported bytes
include declared device bindings, which consume no host staging. Native
transfer staging has its own queue budget. A failed graph command
preserves host outputs but cannot roll back writes to device memory.

### Device page pool and scratch planning

The [page pool](../../sw/runtime_b2/include/aigpu/native_pool.hpp) uses
power-of-two heaps and a binary buddy allocator. Page and heap sizes
are powers of two. A new heap is at least as large as the rounded request.
Capacity limits usable heap storage. Each allocation charges the smallest
power-of-two page count that covers the request. Each heap asks the
device for up to one extra page minus one byte for alignment. Backend
allocator rounding can add more. `stats()` separates requested, charged,
capacity and backing bytes. `heaps()` reports largest contiguous free
blocks. Fragmentation may prevent an allocation despite spare bytes
elsewhere. Contents are uninitialized. Views, bound parameters, native
queue payloads and compiled commands keep their leases live.

A `Pipeline` preflights one batch and plans a single aligned scratch
arena. Declare one binding per scratch slot per stage. The first use
must be a full write and every later user must stay within the declared
size. Lifetimes include both endpoint stages. Size-first and chronological
packing orders compete on total bytes. A verifier checks alignment,
bounds and every simultaneously live pair. The runtime binds permanent
and temporary arguments separately and rejects overlapping permanent
and scratch storage. `bind` returns a batch retaining its arena.
`Bridge::pipeline` instead allocates on execution, allowing repeated
graph launches to reuse the same pooled memory.

The [live checks](../../tests/runtime_b2/native) include concurrent
submitters, pitched transfers, guard bytes around 3D launch results,
page fragmentation, scratch lifetime reuse, four-stage affine batches
and graph replay of resident split-K INT8 projections checked against
an independent host dot product.

## C clients

The [C17 API](../../sw/runtime_b2/include/aigpu.h) exposes the host
scheduler through a separate Linux shared library. Its optional headers
cover [graphs](../../sw/runtime_b2/include/aigpu/graph.h),
[profiles](../../sw/runtime_b2/include/aigpu/profile.h),
[sparse and managed memory](../../sw/runtime_b2/include/aigpu/memory.h)
and [tensor views](../../sw/runtime_b2/include/aigpu/tensor.h). The
`AIGPU_1.0` symbol version applies to these host functions. The current
build targets the configured host architecture and its C data model.
Keep the DSO loaded while any work, API call or reference is live.

Use a fresh configuration as above. The C checks require a C17 compiler
and GNU `nm` in addition to the host tools. They compile real C callers
and match their imports and the shared library exports to the headers.

```sh
make -j1 -C tests/runtime_b2/capi check
make -j1 -C tests/runtime_b2/capi SANITIZE=address,undefined check
make -j1 -C tests/runtime_b2/capi SANITIZE=thread check
lib="$PWD/sw/runtime_b2/capi/obj/release"
cc -std=c17 -I"$SRC/sw/runtime_b2/include" example.c -L"$lib" -Wl,-rpath,"$lib" -laigpu -pthread
./a.out
```

Save this example as `example.c`. The download follows the fill on the
same stream and propagates an asynchronous failure to the copy call.

```c
#include <aigpu.h>
#include <stdio.h>

int main(void) {
  aigpuContext ctx = 0;
  aigpuStream stream = 0;
  aigpuBuffer buffer = 0;
  aigpuTicket done = 0;
  aigpuReadback readback = 0;
  uint8_t bytes[16];
  size_t size;
  int code = 1;
  if (aigpuContextCreateHost(NULL, &ctx) ||
      aigpuStreamCreate(ctx, AIGPU_PRIORITY_NORMAL, &stream) ||
      aigpuBufferAllocate(ctx, sizeof(bytes), &buffer) ||
      aigpuStreamFill(stream, buffer, 27, &done) ||
      aigpuStreamDownload(stream, buffer, &readback) ||
      aigpuReadbackCopy(readback, bytes, sizeof(bytes), &size)) {
    fprintf(stderr, "%s\n", aigpuLastError());
  } else if (size == sizeof(bytes)) {
    code = 0;
    for (size_t i = 0; i < size; ++i) {
      code |= bytes[i] != 27;
    }
  }
  if (ctx) {
    aigpuContextClose(ctx);
  }
  aigpuHandle objects[] = {readback, done, buffer, stream, ctx};
  for (size_t i = 0; i < sizeof(objects) / sizeof(objects[0]); ++i) {
    if (objects[i]) {
      aigpuRelease(objects[i]);
    }
  }
  return code;
}
```

### Handle and error rules

* Each successful handle output transfers a reference, including query
  results such as `aigpuGraphPlanNode`. Transfer an existing reference
  or call `aigpuRetain` before giving another thread independent
  ownership. Release each reference exactly once with `aigpuRelease`.
  Handles are local to a library instance. They encode a slot and a
  generation. Stale and wrong-type tokens return `AIGPU_INVALID_HANDLE`.
* A successful lookup keeps the object alive for the call. Final release
  invalidates the token while admitted work and derived views can still
  hold the underlying resource. Close and drain contexts before tearing
  down callers or callback code. A retained host mapping keeps its
  pointers valid until the final mapping reference goes away.
* Supply valid arrays and strings, and distinct writable destinations
  for outputs. Keep them alive for the call. Initialize options through
  their matching initialization functions. A null options argument
  selects defaults. Use nonempty labels of at most 256 bytes. On
  failure, discard outputs except documented status and sizing results.
* A submit call reports admission. Wait or query a ticket for the
  execution result. A completion includes the root job of a propagated
  failure. Wait durations use signed-range nanoseconds with
  `AIGPU_WAIT_FOREVER` as the designated infinite value. Copy the
  current thread's `aigpuLastError()` string before another status call.
  Use `aigpuTicketMessage` for the asynchronous diagnostic.
* A successful `aigpuCallbackCreate` transfers ownership of user data
  when a destructor was provided. The destructor can run on a worker.
  Keep both functions reentrant and avoid blocking a worker on work
  scheduled in the same context. Non-success discards staged writes.
  Reserved statuses such as `AIGPU_PENDING` become
  `AIGPU_CALLBACK_FAILED`. Foreign exceptions must stay inside the client.
* A mutable graph or capture admits one operation at a time. Concurrent
  entry can return `AIGPU_BUSY`. Capture mutations require the creating thread.
  Plans, trace records, mapping reports, page lists, fault lists and graph
  profiles are independent immutable snapshots. An empty context trace
  returns `AIGPU_BUSY`. A fault drain can succeed with an empty list.

## Native C extension

The [device and DMA](../../sw/runtime_b2/include/aigpu/native.h),
[kernel](../../sw/runtime_b2/include/aigpu/native_kernel.h) and
[pool](../../sw/runtime_b2/include/aigpu/native_pool.h) headers provide an
optional C binding to the Vortex2 adapter. The extended DSO exports both
the host and native APIs. Link one DSO per process. A token created in
one library's registry cannot be passed to another. Follow the C++ native
build prerequisites above, including the device toolchain, generated
headers, RV64 kernel library and SimX dispatcher.

```sh
make -j1 -C sw/runtime_b2/capi NATIVE=1
make -j1 -C tests/runtime_b2/capi_native check-native
lib="$PWD/sw/runtime_b2/capi/obj/release/native"
export LD_LIBRARY_PATH="$lib:$PWD/sw/runtime:${LD_LIBRARY_PATH:-}"
```

For a separate configured RV64 runtime, pass `VORTEX_RT_LIB` and
`VORTEX_KN_PATH` to the test makefile and use the same runtime library
directory in the loader path. Include both `sw/runtime_b2/include` and
`sw/runtime/include` from the source tree. Link with `-laigpu -lvortex`.
Set `VORTEX_DRIVER=simx` before starting a SimX client. The suite includes
a process with the driver variable unset to verify explicit selection.

Create a queue and submit operations on native regions for asynchronous
copies. Keep download objects for readback. Use native event lists to
order overlapping work on different queues. To compose with the host DAG,
create a bridge with a stream and a queue, record bridge commands, then
submit in that stream's context. Host buffer transfers participate in
the ordinary staging and conflict checks. This also allows a bridge upload
to depend on a decompression command through its output buffer.

The launch API captures argument bytes, patches address bindings, and
retains indirect buffer leases. A batch collects up to 32 launches. The
pipeline owns a scratch layout. Binding it to a pool obtains a lease
retained by the resulting batch. A pipeline command instead obtains a
lease on each replay. Query a heap snapshot when inspecting fragmentation
concurrently with allocations. Scratch offsets are relative to the
pipeline workspace.

Use a native client for an external library that needs borrowed Vortex2
handles. Register the optional module and device operands when creating
the client. An exclusive call drains the queue before returning. Its
callback can issue work only on the supplied queue. A bridge client
command can additionally use staged host arguments. Runtime staging
survives the queue drain. A callback that issues transfers from its own
temporary storage must finish those transfers before that storage expires.
Failed commands discard staged host writes. Already executed native
operations can have irreversible device-side effects.

## Byte-stream decompression

The [C++ decoder](../../sw/runtime_b2/include/aigpu/codec.hpp) and
[C decoder](../../sw/runtime_b2/include/aigpu/codec.h) expose direct
record decoding and replayable host commands. Select either software
decoding or a connected byte-stream port when creating the decoder.
Port decoding requires the caller's cycle callback and has no automatic
fallback. Envelopes and checksums run on the host for either backend.

| Format | Contract |
| --- | --- |
| LZ4 block | Independent raw block, with terminal literals and final match constraints |
| Snappy block | Raw block including the length varint, maximum distance 65,536 |
| DEFLATE | Raw RFC 1951 stored, fixed and dynamic blocks without a dictionary |
| gzip | One RFC 1952 member, including optional extra fields, name, comment and header CRC |
| zlib | One DEFLATE stream with a 32 KiB window, no dictionary, verified Adler-32 |
| Snappy stream | Stream identifiers, padding, skippable extensions, compressed and verbatim chunks with masked CRC32C |
| LZ4 frame | One independent-block frame with header checksum, optional size, block and content checksums |

Specify the exact expected length, including zero for an empty record
in a direct decode. Every frame consumes the entire input. The optional
request CRC-32 covers the whole decoded record. The decoder verifies
all checksums required by the selected format even without a request CRC.
Verbatim chunks never require a port transaction. Compressed LZ4 frame
blocks have no advertised output length, so the host scans token lengths
without copying payloads before submitting the raw descriptor.

```cpp
#include <aigpu/codec.hpp>

std::vector<std::uint8_t> unpack() {
  using namespace aigpu::b2;
  auto decoder = codec::Decoder::software();
  const std::uint8_t block[] = {0x40, 'a', 'b', 'c', 'd'};
  Context context;
  auto stream = context.stream();
  auto source = context.allocate(sizeof(block));
  auto output = context.allocate(4);
  stream.upload(source, block, sizeof(block));
  codec::Job job{output, source, {codec::Format::lz4, 0xed82cd11}};
  stream.submit(decoder.command(job));
  return stream.download(output).get();
}
```

A batch holds up to 512 jobs. Supply nonempty runtime buffer slices.
Inputs may alias destinations. Every destination must be disjoint from
the other destinations. Each replay snapshots current input, decodes in
array order and publishes staged outputs only if all jobs succeed.
The first failure stops the batch. Byte budgets cover the sum of jobs,
and the context's own staging limit also applies. Record counts fit
unsigned 32-bit port fields and host pointer differences. The container
block limit counts Snappy chunks including padding and stream markers,
LZ4 data blocks or a single raw stream for DEFLATE and its wrappers.

Statistics count completed decode attempts, including a successful
record discarded after a later batch failure. Validation failures before
execution contribute nothing. Input bytes count whole attempted records.
Output bytes count successful records. Port counters instead track
accepted stream bytes, including provisional output on a failed parse.
Counters saturate at the maximum unsigned 64-bit value.

### Connecting a port

One decoder and all its copies serialize raw transactions to the same
callback. Use a single owner per physical interface. Drive the request
and source signals, evaluate combinational outputs, capture the sample,
then advance one rising edge. Each transaction starts with two reset
cycles. Request fields stay stable through acceptance. Input bytes follow
and remain valid until accepted. Output and response ready are asserted
throughout the transaction. The port must drain every promised input byte
before returning a response, including for malformed data. Output stays
provisional until response, size and checksum validation succeed.

The per-block cycle limit includes initialization and stalls. A watchdog
or lost protocol triggers one additional best-effort reset cycle and a
backend failure. The cycle callback itself must return. Avoid recursive
calls or waits on the same port from a callback. Closing a context or
releasing a decoder does not interrupt a blocked callback. C creation
transfers ownership of callback data only upon success, if a destructor
was supplied. Final release can occur on a worker thread.

### Decoder checks

Run the software suite with Python 3.10+ and the native liblz4, libsnappy
and libxxhash libraries available to Python's dynamic loader. The port
suite additionally uses Verilator with assertions enabled. It connects
the decoder to the standalone decompression RTL and checks the raw
and framed corpora, worker commands and the C port, including watchdog
and protocol error controls. The reserved raw wire codec has no public
request and stays in the standalone RTL suite. These checks give no SoC
routing, bandwidth or physical device evidence.

```sh
make -j1 -C tests/runtime_b2/codec check
make -j1 -C tests/runtime_b2/codec SANITIZE=address,undefined check
make -j1 -C tests/runtime_b2/codec SANITIZE=thread check
make -j1 -C tests/runtime_b2/codec check-port
```

## Topology-aware host collectives

[The collective library](../../sw/ccl/include/aigpu/ccl/host.hpp) builds
immutable communication schedules and executes them over host buffers.
The standalone archive needs a C++17 compiler and the repository's scalar
format definitions. The optional [runtime adapter](../../sw/runtime_b2/include/aigpu/collective.hpp)
binds a schedule to B2 streams and graphs. These paths perform arithmetic
on the host. The link profiles describe a topology supplied by the caller.
The cost model does not measure hardware, transfer data over that fabric,
or represent a SimX memory timing result.

Run the numerical, topology, schedule, participant, tensor and stream
tests in a configured build directory.

```sh
make -j1 -C tests/ccl check
make -j1 -C tests/ccl check SANITIZE=address,undefined
make -j1 -C tests/ccl check SANITIZE=thread
```

The standalone release archive is
`sw/ccl/obj/release/libaigpu_ccl.a`. For the stream adapter, link
`sw/runtime_b2/ccl/obj/release/libaigpu_b2_ccl.a`, the collective archive
and `sw/runtime_b2/obj/release/libaigpu_b2.a` in that order, with
`-pthread`. Add the `sw/ccl/include` and `sw/runtime_b2/include` source
directories to the include path.

### Tensor-parallel example

The following three ranks hold hidden-axis shards for two tokens. The
shards have widths 2, 1 and 2. The returned arrays each contain the two
reassembled rows.

```cpp
#include <aigpu/ccl/tensor.hpp>
#include <vector>

std::vector<float> join_shards() {
  using namespace aigpu::ccl;
  auto topology = Topology::grouped({2, 1}, {Fabric::d2d, 20, 100000},
                                    {Fabric::pcie, 500, 16000});
  auto operation = TensorRequest::all_gather(Type::bf16, {2, 5}, 1, {2, 1, 2});
  auto plan = TensorPlan::compile(topology, operation);
  std::vector<Bytes> data{
    encode(Type::bf16, {1, 2, 6, 7}),
    encode(Type::bf16, {3, 8}),
    encode(Type::bf16, {4, 5, 9, 10})
  };
  auto results = execute(plan, data);
  return decode(Type::bf16, results.front().bytes);
}
```

A [TensorPlan](../../sw/ccl/include/aigpu/ccl/tensor.hpp) uses C-order
tensors of rank one through eight. Axis lengths describe gather inputs
or scatter outputs in rank order. Their sum must equal the extent of
the full tensor. Omitting lengths selects equal partitions. For
`all_to_all_v`, set the exchange axis to zero in the shape and supply a
source-major matrix of lengths. Input rows at each source are ordered by
destination and output rows at each destination by source. For instance,
a two-rank exchange of hidden vectors of width H with lengths
`{2, 3, 1, 0}` uses shape `{0, H}` and axis 0. Input heights are 5 and 1.
Output heights are 3 and 3. Empty shards retain their dimensions.
An entirely unused rank operand, such as the input of a non-root
broadcast participant, has empty shape.

The mapping decomposes each rank tensor into contiguous runs of the
rank-major packed array. A single segment may cross multiple runs. Host
execution reads and writes those runs directly from rank workspaces.
`TensorLayout::pack` and `unpack` also expose explicit conversions.
Use the lower-level `Plan` with `Request` for flat buffers. Counts there
are in elements, and layout offsets and lengths are in bytes.

### Planning and traffic accounting

`Topology::create` accepts one through 128 distinct host, device, die and
partition tuples. The graph is directed and must be strongly connected.
Multiple ports can connect the same endpoints. A nonzero contention ID
groups links sharing a serialization budget. Profiles specify latency
in nanoseconds and payload bandwidth in bytes per microsecond.
`Topology::subset` uses an induced graph in the requested rank order.

The planner computes shortest paths for a representative packet and
chooses a deterministic cycle with bounded reversals. An explicit
algorithm selects one construction. Automatic selection compares all
four schedules that fit the supplied bounds.

- The ring splits an all-reduce into reduce-scatter and all-gather.
  The owner of each segment rotates in cycle order. Rooted transfers
  stop when their directed path reaches its destination.
- Double tree alternates two binary heaps on opposite rank orders.
  Each stripe reorients its tree for its owner. A reduction flows from
  leaves to root before any required fanout.
- Hierarchical scheduling connects the ranks of each device to a
  representative, rotating that choice by stripe. A tree connects the
  representatives across devices.
- Pairwise scheduling uses direct rank transfers staggered by distance
  on the chosen cycle.

Round estimates take the maximum of the longest individual
store-and-forward path and the busiest link or shared group. The score
sums those round estimates. It excludes computation, software overhead
and any additional queueing. The tie breakers are routed bytes, total
workspace, transfers and rounds. `Plan::candidates()` retains the
individual estimates or rejection reasons. `Plan::links()` counts every
modeled hop. `Statistics::payload_bytes` counts actual endpoint payloads
including explicit relays in the schedule.

Packets and workspaces have caller-configurable limits. The hard bounds
are 262,144 segments, 2,097,152 transfers and 8,388,608 modeled hops.
Staging limits cover the per-rank packet arena and output array. They
exclude planner metadata, external transport queues, user buffers and
the optional runtime adapter's argument snapshots. The compiler checks
input/output coverage and propagates symbolic contributors along every
path to catch missing inputs, duplicate reductions and premature reads.

### Numerical and publication contract

The scalar formats are FP32, FP16, BF16, E4M3FN, E5M2 and signed INT8.
Storage is little endian. Copy operations preserve every bit pattern.
Reductions reject nonfinite inputs. Sum and mean use a compensated pair
of binary64 values per element. Product uses a normalized significand
and exponent pair. Minimum and maximum retain the negative and positive
zero respectively on a signed-zero tie. All arithmetic packets use 16
bytes per element. The reduction order follows the chosen schedule.
Different trees can produce different rounding errors. Mean divides by
the communicator size before final narrowing. Conversion rounds ties
to even. Results exceeding the finite destination range saturate and
increment the saturation count per output element, or fail the whole
operation with `Overflow::reject`. The range check uses the final
binary64 value. A contribution too small to change that value, such
as adding one to the largest finite FP32 value, does not count as a
saturation.

For `execute`, supply every rank together. Buffers must have exactly the
declared lengths and remain valid for the call. Separate outputs must
be disjoint. Inputs may overlap each other or any output. All reduction
results are checked before publishing any output bytes. A failure leaves
the user destinations unchanged.

`Participant::begin` snapshots just one rank for transport integrations.
Process only the event returned by `next()`, using `send` on the source
and `receive` on the destination. Consume or copy the returned bytes before
the next operation on that participant. Invalid event order or extent
leaves the cursor unchanged. A corrupt accumulator aborts the rank.
`finish` consumes a completed result once. The caller is responsible for
agreement on the exact plan, matching events and all-rank publication or
abort. The packet checks do not authenticate peers.

### B2 commands

`b2::collective` accepts a plan and one pair of buffers per rank. Use
default buffers for zero bytes. `collective_views` accepts tensor plans
and optional affine B2 views. It packs strided inputs and scatters to
strided outputs while preserving padding. A missing view denotes zero
bytes. These commands snapshot inputs, support in-place execution, and
require disjoint writable storage including padding. Non-contiguous
views each need an additional temporary of their logical size.
An optional 32-byte record stores transfer count, payload bytes, combined
elements and saturated elements as four little-endian unsigned 64-bit
values. Publication of the record and all rank outputs shares the same
host-command transaction. Use `CollectiveStats::read` on its download.

Normal queue and graph ordering applies. A collective occupies one host
worker. An independent compute stream may run concurrently on a second
worker. Submit an explicit dependency to require another stream's
success. The runtime test holds independent work active through a
completed collective, replays and updates graph-bound reductions and
checks that failed arithmetic leaves all prior destinations intact.

### C17 and NumPy collectives

The [C interface](../../sw/ccl/include/aigpu/ccl.h) and
[Python package](../../sw/ccl/python/aigpu_ccl/) run the same host
planner and packet arithmetic as the C++ interface. They use logical
ranks and host memory. The library has no device driver dependency.
A profile supplies candidate cost estimates only.

Run in a configured build directory with `SRC` set to the source root.

```sh
make -j1 -C sw/ccl/capi
export AIGPU_CCL_LIBRARY="$PWD/sw/ccl/capi/obj/release/libaigpu_ccl.so"
export PYTHONPATH="$SRC/sw/ccl/python:$PYTHONPATH"
make -j1 -C tests/ccl/capi check
make -j1 -C tests/ccl/capi check SANITIZE=address,undefined
make -j1 -C tests/ccl/capi check SANITIZE=thread
```

The release check builds and runs a C17 client and Python tests. The
sanitizer checks exercise the C client and native implementation.
The Python package requires Python 3.10 or later and NumPy. It loads
only an explicitly selected shared object. The additional dtype test
uses `ml_dtypes` and runs independently.

```sh
python3 -B -W error "$SRC/tests/ccl/capi/optional_dtypes.py"
```

#### C ownership and errors

Include `aigpu/ccl.h` with the source `sw/ccl/include` directory on the
include path. Link `-laigpu_ccl` from the directory containing
`$AIGPU_CCL_LIBRARY`. Use `aigpuCclVersion()` to check the ABI version.
Every create, subset, compile and begin call returns one owning
reference on success. Retain before sharing ownership. Release every
reference with `aigpuCclRelease`. A compiled plan owns its topology and
partition data, and a running participant owns its schedule and input
snapshot. Each successful lookup keeps the referenced state alive
through that call. Applications must synchronize access to user arrays.

Initialize requests with zeros and set `struct_size` to the size of
the complete structure. Set the operation, type and active dimensions.
Use `root` for a rooted operation or the source of a point-to-point
transfer. Set `destination` only for a point-to-point transfer.
For defaults, pass a null options pointer. To change budgets, start
from `aigpuCclDefaultOptions`. Record inspection uses zero-based rank,
candidate, round, segment, link and transfer indices. `aigpuCclGetPlan`
reports the counts. An unused tensor has zero dimensions. A present
empty tensor retains its shape.

A status of `AIGPU_CCL_OK` indicates success. On failure use
`aigpuCclStatusName` and copy `aigpuCclLastError` on the same thread
before another status-returning call. The library reports invalid
handles, request sizes and enumerations, shape mismatches, resource
limits, numerical failures and invalid packet transitions separately.
Caller pointers must reference valid, sufficiently sized storage.
A zero-byte operand may use a null pointer.

For local execution, pass a binding per rank to `aigpuCclExecute`.
The optional statistics record must be disjoint from all payloads.
For an external transport call `aigpuCclBegin` once per rank. A step
from `aigpuCclNext` gives the peer and exact byte count for
`aigpuCclSend` or `aigpuCclReceive`. A finish step gives the local
output byte count. Release each participant even if the transfer fails.

#### Using rank tensors

A Python rank tensor must be an aligned, C-contiguous NumPy array in
native little-endian storage. Accepted dtypes include `float32`,
`float16`, `int8` and `uint16`. **Unsigned 16-bit arrays carry raw
BF16 encodings.** The optional dtypes `ml_dtypes.bfloat16`,
`float8_e4m3fn` and `float8_e5m2` carry the corresponding encodings.
Use `encode` from FP32 and `decode` to FP32 for finite conversions.

```python
import numpy as np
import aigpu_ccl as ccl

shards = [np.array([[1, 2], [6, 7]], np.float32),
          np.array([[3], [8]], np.float32),
          np.array([[4, 5], [9, 10]], np.float32)]
full = ccl.all_gather(shards, axis=-1)
pieces = ccl.reduce_scatter(full, lengths=[2, 1, 2], reduction="mean")
for result, original in zip(pieces, shards):
    np.testing.assert_array_equal(result, original)

encoded = [ccl.encode(array, np.uint16) for array in full]
sums = ccl.all_reduce(encoded)
np.testing.assert_array_equal(ccl.decode(sums[0]), full[0] * 3)
```

One-shot operations construct a uniform topology with zero latency and
one nanosecond per byte by default. Supply `topology=` to use a different
model. A given plan can be reused with different operands of the same
shape and dtype. `Plan.execute` accepts supplied output arrays with
`outputs=` and returns both output references and statistics. For an
unused rank operand pass `None`. For an empty shard supply an array with
its exact shape. Neither resize nor mutate any participating array
concurrently with execution.

```python
import numpy as np
import aigpu_ccl as ccl

local = ccl.Profile("d2d", 20, 100000)
remote = ccl.Profile("pcie", 500, 16000)
counts = [[2, 1, 0], [1, 0, 1], [0, 1, 0]]
request = ccl.Request("all_to_all", np.float32, (0, 4), lengths=counts)
with ccl.Topology.grouped([2, 1], local, remote) as graph:
    plan = ccl.Plan.compile(graph, request, ccl.Options(packet_bytes=256))
with plan:
    inputs = [np.full((sum(row), 4), rank, np.float32)
              for rank, row in enumerate(counts)]
    execution = plan.execute(inputs)
    np.testing.assert_array_equal(execution.outputs[1][:, 0], [0, 2])
    assert execution.stats.payload_bytes == plan.info.estimate.payload_bytes
```

Use context managers or `close()` on topologies, plans and participants.
Metadata snapshots remain readable after closing a plan. Each native
operation holds a temporary reference during its call. A concurrent
close prevents new operations, while a call holding that reference may
complete. Native failures become `CollectiveError` with a `Status` and
detail string. Python-side type and extent checks use `TypeError` or
`ValueError`. `Plan.begin` exposes the same event cursor as the C API
for integrations supplying their own transport.

#### Expert dispatch and combination

`ExpertRouting` accepts one destination rank per global expert ID and
a pair of aligned C-contiguous matrices per source. Expert IDs use
signed or unsigned 32-bit or 64-bit integers. Gate weights use FP32.
The matrices have shape `[tokens, top_k]` with distinct experts per
row. Token counts and top-k widths may vary across ranks.

A zero weight suppresses the assignment. Positive finite weights
compete for optional per-expert capacities across all sources. Negative
and nonfinite weights are invalid. Policy `score` selects the largest
weights with stable ties in source, token and lane order. Policy
`first` selects directly in that order. By default surviving weights
retain their values. Set `normalize=True` to divide by the surviving
weight sum per token. An entirely dropped token produces zeros.

The route snapshots all metadata, including the source-major count
matrix, accepted expert sizes, fanout and per-destination expert slices.
The default assignment limit is 1,048,576 token slots across all sources,
including suppressed slots. The hard bound is 16,777,216 slots and
65,536 experts. `ExpertExchange` separately limits the final weighted
FP32 result size to one GiB by default. These budgets exclude NumPy
permutations, intermediate results, float64 sums and callback storage.

```python
import numpy as np
import aigpu_ccl as ccl

ids = [np.array([[1, 0], [2, 1]], np.int32),
       np.array([[2], [0], [1]], np.int32)]
weights = [np.array([[.5, .5], [.7, .3]], np.float32),
           np.ones((3, 1), np.float32)]
routing = ccl.ExpertRouting([1, 0, 1], ids, weights, capacity=2, normalize=True)
inputs = [np.ones((2, 4), np.float32), np.ones((3, 4), np.float32)]
with ccl.Topology.uniform(2) as graph:
    with ccl.ExpertExchange(graph, routing, (4,)) as exchange:
        result = exchange.run(inputs, lambda rank, expert, rows: rows * (expert + 1))
np.testing.assert_array_equal(result.outputs[0][:, 0], [1.5, 3])
np.testing.assert_array_equal(result.outputs[1][:, 0], [3, 1, 2])
assert routing.dropped == 1
```

For batched expert implementations call `dispatch` and `combine`
separately. Each destination receives a tensor grouped by global
expert ID, then by source, token and lane. Its `routing.targets[rank]`
contains slices and source provenance. Preserve this row order in the
expert outputs. The return collective uses transposed counts. The
caller may select different input and output feature shapes and scalar
formats. Weighted combination accumulates in float64 in original lane
order and rejects nonfinite values and FP32 overflow. Dispatch and
return traffic statistics count the native host collectives only.

### Local process transport and communicators

For C17 and Python bindings, process meshes, variable-size tensor
redistribution, expert routing and vocabulary projections, see
[Local distributed collectives](b2_distributed.md).

The optional C++17 transport runs one rank per worker on Linux. It uses
private connected Unix-domain streams with bounded waits and no network
listener. All participating ranks must be trusted. The frame checksums
detect corruption and provide no authentication. The transport works with
the same tensor plans as the local executor. Topology and route estimates
still describe the supplied model. Actual data travels directly between
the scheduled transfer endpoints, through the host kernel.

Build from a configured tree with zlib development headers. The process
launcher uses the GNU spawn directory action, eventfd and Linux pidfds.
Use glibc 2.29 or later and a kernel with pidfd_open (Linux 5.3 or later).

```sh
make -j1 -C tests/ccl/transport check
make -j1 -C tests/ccl/transport check SANITIZE=address,undefined
make -j1 -C tests/ccl/transport check SANITIZE=thread
```

Link `sw/ccl/transport/obj/release/libaigpu_ccl_transport.a` before
`sw/ccl/obj/release/libaigpu_ccl.a`, with `-pthread -lz`. The optional
B2 adapter archive goes before the transport and requires the B2 runtime
archive after the CCL libraries.

#### Running one rank

Use `Communicator::local` to create independent ranks for host threads.
Supply enough workers to progress all ranks concurrently. All participants
enter the same operations in the same order with matching user tags.
`Program::prepare` saves an immutable manifest for repeated executions.

```cpp
#include <aigpu/ccl/transport.hpp>
#include <cassert>
#include <future>

int main() {
  using namespace aigpu::ccl;
  using namespace aigpu::ccl::transport;
  auto world = Communicator::local(2, 1701);
  auto topology = Topology::uniform(2, {Fabric::pcie, 800, 32000});
  auto request = TensorRequest::all_reduce(Type::f32, {2});
  auto program = Program::prepare(TensorPlan::compile(topology, request));
  auto run = [&](Communicator rank) {
    auto values = encode(Type::f32, {float(rank.rank()), 1});
    auto result = rank.execute(program, {values.data(), values.size()}, {41});
    assert(result.report.sequence == 1 && result.report.epoch == 1701);
    assert(result.global.combined_elements == 2);
    assert(decode(Type::f32, result.local.bytes) == std::vector<float>({1, 2}));
  };
  auto task = std::async(std::launch::async, run, world[1]);
  run(world[0]);
  task.get();
}
```

A `Communicator` copy shares one rank's sequence, cancellation and
lifetime. A rank permits one active operation. Concurrent entry returns
an order error without affecting the owner. The default deadline is
30 seconds. Set `Call::timeout` from one millisecond through 24 hours.
The clock starts on entry and covers plan agreement, transfer and
completion. Local computation observes the deadline at phase boundaries.
Socket I/O uses nonblocking calls and a steady-clock deadline, including
under backpressure and interrupted waits. Inspect `progress()` to see
the completed sequence number and active and aborted flags.

A failure after sequence reservation permanently aborts the rank.
`abort()` also interrupts pending socket waits from another thread.
Peers may observe different errors, including connection failure or a
deadline. Recover by creating a fresh mesh with a new nonzero epoch.
Do not retry on the old stream. A local failure before entering the
collective, such as invalid timeout configuration, does not reserve
a sequence. The caller must then arrange participation or cancellation.

#### Agreement and traffic

The first operation checks peer identities across the entire mesh. Every
64-byte little-endian frame header identifies protocol version, epoch,
sequence, operation kind, stage, tag, group size, endpoints, event and
payload length. The receiver checks header and payload CRC32 values.
For tensor execution, rank zero compares each manifest byte for byte
before authorizing payload exchange. The manifest covers the request,
shape and partitions, topology, selected algorithm, routing sample size,
rank order, segmentation and every transfer. Supplying a plan with the
same element count and a different shape fails agreement.

Each rank follows its increasing subsequence of global transfer IDs.
As long as all ranks progress, the earliest outstanding transfer always
has both endpoints available. This allows packets larger than a socket
buffer. Each receiving participant validates and combines the packet.
Every rank stages the result and reports sends, receives, bytes, combined
elements and saturation count. Rank zero checks schedule totals and
broadcasts the decision before any successful return. A crash during
this final broadcast can leave some ranks committed and others aborted.
Applications needing durable recovery must checkpoint separately.

`Outcome::global` counts collective transfers, payload and arithmetic.
`Report` gives this rank's elapsed wall time in nanoseconds and actual
stream bytes including headers and control messages. The separate data
payload fields exclude control traffic. Wait counts count socket polls.
A subgroup descriptor transfer counts its marker byte and excludes
kernel ancillary data. Model estimates, stream measurements and device
counters belong to separate domains.

The default packet and manifest limits are each 16 MiB. Use `gather`
for rank-ordered short byte records. `lengths` collects an axis length
per rank and `counts` collects one row of destination lengths per source,
returning the full source-major matrix for all-to-all. Each record is
limited to 64 KiB by default. The directory defaults to 4 MiB including
four bytes for the rank count and four bytes per record length.
`barrier` synchronizes without returning data.

#### Workers and subgroups

`Mesh::create` allocates one connected socket pair per unordered rank
pair. Size descriptor limits for the quadratic mesh plus application
files, temporary duplicates and pidfds. `Communicator::attach` accepts
one borrowed descriptor per remote rank and -1 at the local rank. It
checks the socket type and identity and duplicates the row. Close all
original descriptors promptly after attachment or inheritance so a
departing peer produces EOF. Using another protocol on these private
connections invalidates the session.

`Job::launch` in `aigpu/ccl/process.hpp` starts one executable per
rank. Give an absolute executable path, literal argument vector and
optional working directory for each `Worker`. No shell or PATH search
runs. The parent must own child reaping with default SIGCHLD handling.
Children inherit the environment, signal mask, stdio and other ordinary
descriptors lacking close-on-exec. Only each worker's own socket row
survives exec from the private mesh. Consume the final startup argument
once with `Job::join(argv[argc - 1])` in the launched worker. Reject
unexpected worker failures at the application level and exit nonzero.

Only one caller may wait on a job. The timeout starts at `wait`. A
nonzero child exit, signal, timeout or cancellation terminates remaining
workers with SIGTERM followed by SIGKILL after the grace period. Reaping
can outlast the timeout. Destruction of a live job kills and reaps its
direct children. Descendants are outside the job. A successful job
report confirms process exits only. Validate outputs in the workers.

All ranks can call `split(epoch, color, key)` with a common new epoch
different from the parent. Equal colors form groups ordered by key, then
parent rank. Supplying an empty optional color participates while
joining no group. The result gives a child communicator and the ordered
parent members suitable for `Topology::subset`. The first member creates
a fresh private mesh and distributes rows using SCM_RIGHTS. Each child
inherits its local limits, starts at sequence one on first use and can
run concurrently with the parent and other groups. Successfully formed
groups have independent cancellation and socket lifetimes.

#### B2 stream and graph submission

Include `aigpu/distributed.hpp` and submit `distributed` for contiguous
buffers, `distributed_views` for affine rank tensors, or
`distributed_barrier` to a B2 stream or graph. Give one independent
worker to each active rank and sequence uses of a given communicator
explicitly. A command stages its output and optional 136-byte statistics
record in the local B2 transaction. Read the record with
`DistributedStats::read`. Deadlines start on command execution. If a
dependency failure or cancellation skips one rank, explicitly abort
its session or let peers expire. Scheduling a command on a stream
does not guarantee that the collective has been entered yet.

### Resident RV64 collective kernels

The optional resident engine drives the same schedule as the local
process transport. Each device rank uses a separate worker process, with
its own Vortex2 device, kernel image, queue and pool. Kernels consume and
produce device allocations, including slices with unaligned byte offsets.
The host relays scheduled packets over private Unix sockets. This is a
host-staged path with RV64 computation. It provides no hardware peer DMA
or fabric performance evidence. A host rank can join explicitly by
calling `Communicator::execute` with the same program and tag.

From an RV64 B2 tile build with the Vortex2 kernel library and SimX
runtime already built, run the following targets.

```sh
make -j1 -C tests/ccl/device check-host
make -j1 -C tests/ccl/device check-native
```

The host target checks the address projection, arithmetic, dispatch
validation and completion records without running a device. The native
target builds `kernel.vxbin` from `sw/ccl/device/collective_kernel.cpp`
with floating point contraction disabled. It starts two and three
process jobs with `Device::open("simx")`. Each launch group gets a
separate directory under `resident-workers-*` per rank for simulator
logs. To use existing artifacts from a matching configured build, set
`VORTEX_KN_PATH` to its `sw/kernel` directory and `VORTEX_RT_LIB` to
the runtime directory containing both the loader and SimX driver.
Use `SANITIZE=address,undefined` to instrument the host libraries and
clients. A prebuilt simulator and the device binary remain separate.

The tests cover all nine operations, six data formats and five
reductions, zero-sized ranks, mixed host and device participation,
replayed graphs, driver failures, asynchronous submission, cancellation
and recovery. Verified launch counts on successful paths exclude failed
collectives. Core cycle and instruction samples use the all-core counter
query at worker exit. They are diagnostics with simulator-specific
counter lifetimes, unsuitable for deriving per-collective rates.

Use these archive names in link order under each component's
`obj/release` directory.

| Component | Archive |
| --- | --- |
| `sw/ccl/device` | `libaigpu_ccl_resident.a` |
| `sw/ccl/transport` | `libaigpu_ccl_transport.a` |
| `sw/ccl` | `libaigpu_ccl.a` |
| `sw/runtime_b2/native` | `libaigpu_native.a` |
| `sw/runtime_b2` | `libaigpu_b2.a` |

Add the corresponding CCL, B2 and Vortex runtime include directories,
the Vortex runtime library search path and `-lvortex -lz -pthread`.
The freestanding arithmetic helpers also need `sw/libs` on the include
path. The engine requires a little-endian host, RV64 with F and D, and
the trusted, matching module with entry point `aigpu_ccl_resident_v1`.

#### Compiling a rank

Include `aigpu/ccl/device_plan.hpp` and call
`resident::RankPlan::compile(program, rank, options)` to project an
immutable transport program onto one rank. This step is device
independent. The default maximum lane count is 256, configurable from
1 through 65,536. Each lane handles a strided subset of packed elements.
The projection maps packed indices into row-major tensor offsets and
private arena offsets. It groups contiguous arena runs across pitched
tensor rows into 48-byte entries. Use `locate(side, index)` to inspect
the byte addresses relative to each allocation.

`workspace().total` counts scratch and the private output allocation.
Scratch includes the wire arena, largest incoming arithmetic packet,
mapping tables, lane records and alignment. The default workspace limit
is 512 MiB. Budget separately for the input, retained earlier outputs,
page rounding, command arguments and host staging. Empty shards use
empty handles. The native staging limit must admit the 88-byte dispatch
record for each launch. Reads and writes are chunked to fit the queue.

`work()` gives scheduled element and launch counts and the bytes moved
by native queue reads and writes. This includes packet data, mapping
uploads and report downloads. It excludes command parameters, device
fills, indirect simulator operations and socket protocol traffic. A
successful return checks all these scheduled counts against executed
operations. `Counters::launch_ns` sums host queue intervals from launch
start to end when queue profiling is enabled, otherwise it is zero.

#### Execution and publication

Each nonempty input runs a pack kernel before agreement. Copy operations
retain the exact source bit patterns. Reductions lift finite inputs into
the same 16-byte wire accumulators used by the host. For each incoming
arithmetic packet a device kernel validates and combines the partials,
or accepts an already reduced packet. Other incoming packets are written
directly into the arena. A publish kernel narrows and scatters into each
nonempty private output. Every active lane writes a stamped 32-byte
report with the element count, saturation count and first error. A stale
stamp, impossible count or incomplete dispatch fails the operation.

For repeated use of the same plan and queue, install the mappings once.
The following helper runs inside a worker after loading the module,
creating the pool and joining the communicator.

```cpp
#include <aigpu/ccl/channel.hpp>

namespace ccl = aigpu::ccl;
namespace vx = aigpu::b2::native;

ccl::resident::Result project(const ccl::resident::Engine& engine,
                              const ccl::transport::Communicator& comm,
                              ccl::transport::Program program, vx::Queue queue,
                              vx::Buffer input, vx::Event ready) {
  auto plan = ccl::resident::RankPlan::compile(program, comm.rank());
  auto binding = engine.prepare(queue, plan);
  ccl::resident::Channel channel(comm);
  auto pending = channel.submit(binding, input, {17}, {ready});
  channel.close();
  return pending.get();
}
```

`Engine::run` builds scratch for one call. `Prepared::run` reuses scratch
and omits the initial mapping upload from the per-call counters. Copies
of a prepared binding share one reservation. Concurrent execution of a
busy binding fails before entering the communicator. Use an externally
ordered native queue, wait on input producers through the event list
and keep inputs stable through completion. Allow queue capacity for
setup commands as well as outstanding input producers. A successful
result returns an independent output lease and a transport receipt after
the global decision. As with the host implementation, a failed group
needs a new communication session. A prepared binding can be reused
with another session for the same rank and topology.

For B2 graphs, `Engine::command` uses the native bridge ordering domain.
It copies the result into the caller's device buffer after the global
decision, so input and output may overlap. A failure of this final copy
can partially update that buffer. Optional host counters occupy 88
little-endian bytes, read by `Counters::read`, and exclude this copy.
Order direct native queue accesses separately. The underlying
`Bridge::sequence` retains its declared operands and drains the queue
on success or exception. A callback must still wait for its individual
events to catch errors. Host transaction rollback cannot undo completed
device operations.

#### Progress and cancellation

A `Channel` owns FIFO progress on a dedicated thread for one communicator
rank. Use that rank exclusively through the channel while it is running.
It can wait for peers while the caller submits independent device work.
The default bounds cover 64 pending operations, 256 MiB of input slices
and 256 event dependencies, including the active request. Each retained
slice is charged at its byte extent, even if multiple requests share the
same input. Backpressure rejects an operation before assigning an ID.
Pool allocations, mappings, results and socket buffers have independent
budgets. `stats()` reports pending and peak usage and separates successes,
failures and skipped entries.

A `Pending` handle exposes its ID, a readiness probe, timed waiting and
a repeatable `get()`. Waiting does not cancel. The collective deadline
starts when the operation becomes active and cannot interrupt a running
device command. `close()` drains and joins. A successful drain leaves
the communicator available for further use. `abort()` interrupts socket
waits and makes the session unusable. An active failure also aborts the
session. Unstarted entries then complete with `Code::aborted`. Destroying
a channel with pending work aborts and joins it.

#### Other packet drivers

`aigpu/ccl/driver.hpp` defines the synchronous extension point used by
both executors. `Communicator::drive` calls `begin` on the entering
thread before the initial handshake. Every subsequent `send` and
`receive` names a global transfer index for that rank. A sent span must
contain exactly the scheduled wire bytes and remain valid until the
next callback. Consume an incoming span before returning. Drivers must
validate arithmetic packets even for copies. `finish` stages the result
and returns the saturation count. Publish only when `drive` returns
its receipt. A callback exception after reservation aborts the session.

## Logical partition admission and peer transfers

The [C++17 controller](../../sw/runtime_b2/include/aigpu/partition.hpp)
places groups of host contexts on an explicit inventory. The
[C17 extension](../../sw/runtime_b2/include/aigpu/partition.h) lives in
the host and optional native shared libraries. Each slice runs the
ordinary host scheduler. Admission accounts for logical clusters,
cache ways, channels, queues and bandwidth. Physical scheduling, GPU
page tables, register programming, enforcement against untrusted clients,
PCIe peer DMA and hardware fault reporting remain outside this controller.
A client that can call the host runtime can create independent contexts
or fabrics. A tenant ID is an accounting key.

```sh
make -j1 -C tests/runtime_b2/partition check
make -j1 -C tests/runtime_b2/partition SANITIZE=address,undefined check
make -j1 -C tests/runtime_b2/partition SANITIZE=thread check
make -j1 -C tests/runtime_b2/capi check
```

The partition tests compare placement feasibility against an independent
enumerator, run bidirectional data transfers on single-worker contexts,
and exercise admission rollback, cancellation, retained allocations,
worker teardown and selective quarantine.

### Inventory and placement

A fabric owns 1 to 64 logical devices and 1 to 4,096 registered tenants.
A device has a unique board and die pair. Its array index is the ordinal
used in requests and routes. Bits in its four 64-bit masks name resources
independently. Each mask must be nonempty. Each channel contributes the
same number of bytes. A route authorizes staged transfers from one device
to another. A self-route enables two different slices of the same device
to communicate. The reverse direction requires a separate route.

Each request specifies positive counts of all four resources, a positive
bandwidth share, and ordinary context options. The worker count cannot
exceed the number of queues. The memory limit must fit the requested
channels. An exact mask pins an entire dimension and must have the
requested population. Pinning requires a device ordinal. A zero mask
leaves the dimension free. A tenant's aggregate reservations cover
contexts, workers, memory, per-worker staging summed over workers, queue
slots, dependency edges, trace slots and bandwidth units. Zero is a hard
limit. Use `Budget::unlimited()` to remove limits selectively. These
reservations exclude user callback allocations, transport buffers,
native device memory and graph metadata.

`preview` and `provision` use the same deterministic, bounded search.
A group contains one to 64 requests. The planner first reserves fixed
bits. It tries requests with fewer feasible devices first, breaking ties
by larger memory limit and original order. Compact packing prefers fewer
free clusters, then lower available bandwidth. Spread reverses both
preferences. Both choose lower ordinals and lower free bits on ties.
An affinity can constrain all group members to one board or device, or
require pairwise distinct boards or devices. With `mutual_peers`, every
pair must have a route in both directions. Placement issues no grants.

The default search budget is 65,536 candidate assignments. The hard
limit is 1,048,576. Infeasibility returns `out_of_memory`. Hitting the
search budget returns `out_of_range`. Tenant quota and registration
failures return `access_denied`. A pinned conflict returns `busy`.
A proposal reserves nothing. To reject a stale proposal with `busy`,
repeat the requests and policy with `expected_revision` set to its
revision. Zero disables this guard. Provision publishes all contexts in
request order after every worker pool has been created.

```cpp
#include <aigpu/partition.hpp>

using namespace aigpu::b2::partition;

bool transfer() {
  Device left{0, 0, {0xf, 0xf, 0x3, 0xf}, 1u << 28, 100};
  Device right = left;
  right.die = 1;
  Fabric fabric({left, right}, {{9, Budget::unlimited()}},
                {{0, 1, 4, 4096}, {1, 0, 4, 4096}});
  Request a, b;
  a.device = 0;
  b.device = 1;
  Policy policy;
  policy.affinity = Affinity::distinct_devices;
  policy.mutual_peers = true;
  policy.expected_revision = fabric.preview(9, {a, b}, policy).revision;
  auto group = fabric.provision(9, {a, b}, policy);
  auto peer = fabric.connect(group[0], group[1]);
  auto source = group[0].context();
  auto destination = group[1].context();
  auto from = source->stream();
  auto to = destination->stream();
  auto input = source->allocate(16);
  auto output = destination->allocate(16);
  from.fill(input, 42);
  auto result = peer.copy(from, input, to, output);
  return result.consumer.wait().ok()
      && to.download(output).get() == std::vector<std::uint8_t>(16, 42);
}
```

### Ownership, shutdown and recovery

A slice, a shared context reference, a peer permit or an owning C group
can keep contexts alive. `Slice::context()` gives shared access to the
same context, including its events, graphs, pools and virtual memory
spaces. Ordinary streams do not keep admission open. Closing a slice
invalidates future admission through all existing context and stream
references. Direct context close also drains the partition. Closing,
provisioning or quarantining from a scheduler worker reports
`would_deadlock`.

`close(false)` stops admission and drains. `close(true)` also requests
cancellation for unclaimed jobs. Already claimed callbacks run to
completion. Local dependencies stay ordered. Cancellation of a pending
peer consumer during shutdown detaches its remote edge so an unrelated
producer cannot hold up local teardown. Retirement always releases the
allocation, even on a failed dependency. Once the final worker exits its
dispatch loop, the partition pool seals and releases idle slabs. If
storage remains, the slice enters `retained` and keeps its full allocation
and quota. Returning the last live allocation releases the reservation.
An alias of a retired buffer retains no storage. Explicit slice close
reports `draining` during shutdown. A directly closed or destroyed
context may still appear active until its pool seals.

`quarantine(device, masks, reason)` requires a nonempty subset of the
device resources and a nonzero application-defined reason. It records a
new incident, stops every intersecting slice with cancellation, and
drains them outside the inventory lock. A slice hit by several
incidents keeps the first incident ID. Quarantined bits remain
unavailable until `recover` succeeds. Overlapping active incidents
return `busy`. Recovery also returns `busy` until no charged slice
intersects the incident. Recovery permits new placements and leaves old
contexts closed. Incident IDs are local to the fabric. Inventory
snapshots include open incidents and charged slices. They preserve their
values across recovery. The placement revision can advance on
provisioning, lifecycle transitions and incident changes. Pool and route
counters are sampled independently.

### Peer grants and backpressure

A grant names two distinct, active slices in the same fabric and tenant.
`copy` requires equally sized, nonempty buffers and the correct source
and destination streams. `fence` submits the same dependency with no
payload. Optional wait lists name additional local dependencies on
each endpoint. Ordinary streams still reject foreign tickets.

Admission reserves a shared route packet and its payload bytes. It
validates both commands, stream tails, local hazards, queue limits,
per-command staging limits and an additional consumer dependency under
both scheduler locks. An error admits neither job. The producer snapshots
the source after its dependencies. The consumer becomes runnable only
after local and remote completion, leaving its worker free for unrelated
streams. A producer failure skips publication. The consumer ticket
preserves the original failure cause and job number. Its diagnostic
identifies the originating context across multiple transfers. Individual
ticket cancellation follows ordinary stream rules and waits for
predecessors. A peer grant can be revoked for new submissions while
accepted operations drain.

All permits on a directed route share packet and staging budgets. Packet
exhaustion returns `queue_full`, staging exhaustion `out_of_memory`.
In-flight and peak counters include reservations during admission. The
submitted, delivered, discarded and delivered-byte counters include only
accepted operations and saturate at `UINT64_MAX`. A fence counts as one
packet with zero bytes. Both jobs must release the packet before its
credit returns, including when a remote producer outlives a cancelled
local consumer.

The C API uses `aigpuRetain` and `aigpuRelease` for every handle.
`aigpuSliceGroupGet` and `aigpuSliceContext` return independent owning
handles. `aigpuPeerCopy` and `aigpuPeerFence` reserve both ticket handles
before admission. Release both tickets after use. A successful
`aigpuFabricQuarantine` returns an incident handle. Read its ID with
`aigpuIncidentGetInfo` and use that ID with the originating fabric for
recovery. Releasing the incident handle never changes placement.

## Driver contexts and queues

The optional C++17 adapter in
[drm.hpp](../../sw/runtime_b2/include/aigpu/drm.hpp) connects the
[driver harness](b2_driver.md) to the runtime. It runs the driver's
software queues explicitly. The adapter opens no physical device.
The optional native staging path below uses an existing Vortex2
device and explicit host transfers. No kernel module or accelerator
hardware is required for the host path.

Run the following commands from a configured Linux build directory.
The driver requires Linux UAPI headers including `drm/drm.h`.
The runtime include directory belongs first so that
`<aigpu/memory.h>` selects the runtime C API. The driver queue header
includes its own memory declarations relative to that header.

```sh
make -j1 -C tests/runtime_b2/drm check
make -j1 -C tests/runtime_b2/drm check SANITIZE=address,undefined
make -j1 -C tests/runtime_b2/drm check SANITIZE=thread
```

The following `bridge.cpp` copies 24 bytes through two synthetic memory
domains. Two queue lanes synchronize through a third mapping. The
final download publishes to a host pool allocation through a graph.

```cpp
#include <aigpu/drm_program.hpp>
#include <aigpu/graph.hpp>
#include <cassert>

int main() {
  namespace b2 = aigpu::b2;
  using namespace b2::drm;
  drm_aigpu_resources resources{15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  auto device = MockDevice::create(resources, 4);
  auto file = device.open(100);
  auto lease = file.reserve({0, 3, 8192, 8192, 2, AG_ANY_SLICE}, FaultPolicy::system);
  auto source = lease.allocate(24, Domain::managed).map();
  auto dest = lease.allocate(24, Domain::local).map();
  auto flag = lease.allocate(8, Domain::system).map();

  Encoder encoder(lease);
  encoder.fill64(0, source, 0x1234);
  encoder.signal(0, flag, 11);
  encoder.wait(1, flag, 11);
  encoder.copy(1, dest, source);
  b2::Context context;
  auto stream = context.stream();
  auto host = context.allocate(dest.size());
  Bridge bridge(stream, lease);
  b2::Graph graph;
  auto compute = graph.add(bridge.execute(encoder.finish()));
  graph.add(bridge.download(host, dest), {compute});
  auto result = graph.instantiate().launch(stream);
  if (!result.wait().ok()) {
    return 1;
  }
  auto bytes = stream.download(host).get();
  assert(bytes[0] == 0x34 && bytes[1] == 0x12 && bytes[16] == 0x34);
  device.audit();
}
```

Set `SRC` to the source root. Link the adapters before their dependencies.

```sh
c++ -std=c++17 -I"$SRC/sw/runtime_b2/include" -I"$SRC/sw/driver/aigpu_drm/include" \
  bridge.cpp sw/runtime_b2/drm/obj/release/libaigpu_b2_drm.a \
  sw/runtime_b2/obj/release/libaigpu_b2.a \
  sw/driver/aigpu_drm/obj/release/libaigpu_drm_mock.a -pthread -o bridge
./bridge
```

### Ownership, recovery and accounting

`MockDevice::create` constructs a synthetic PCI image.
`MockDevice::probe` accepts an existing image. Each file retains its
device. For an existing C transport, `File::connect` retains the
caller's lifetime token until the last dependent object is gone. The
token must keep both the callback and opaque state valid. Use a
trusted, nonthrowing, thread-safe endpoint that follows the driver
UAPI. Leave exclusive control of the file's contexts with the adapter.
Do not call back into the owning lease from a request handler.

Files expose snapshots, event reading and acknowledgment, administrative
layout changes, drain, reset and resume. When sensor limits are
configured on the model, publish samples on the mock device. Read
health and recover quarantined resources through an administrator
file. `Monitor` copies share a journal position and aggregate
measurements. A poll integrates up to the supplied budget. An average
requires at least one covered interval and a representable result.
A poll failure may leave an integrated prefix observable in the next
snapshot.

A `Lease` retains one context with a reservation for physical lanes and
memory quotas. Regions retain their objects, mappings and lease.
Commands and programs hold the regions they reference. Last release
attempts unmapping, object deletion and context release in lifetime
order. Failures after unplug or reset are recorded in
`File::cleanup()` without throwing from destructors. Cleanup counters
include failed attempts. Closing the file is the final release path.
New work after loss requires a fresh lease.

### Transfers and faults

An allocation rounds up to whole 4096-byte pages. The public range
omits padding. A whole allocation can have several mappings. Sv48
permits read or read/write access. The allocation remains a management
handle through any mapping. Data transfers and queue commands honor
mapping rights. New mappings, sealing, residency and discard act on
the underlying object. Sealing requires all writable mappings to be
gone or downgraded. It permanently removes write access. Mapping gap
guards influence placement only. `overlaps` and `contains` compare
object-relative byte ranges even across aliases.

For managed allocations use `pages`, `prefetch` and `discard` on whole
pages or a page-aligned suffix through the logical end. Discard
releases contents. A later commit supplies zeros. With manual fault
service, examine `Lease::fault`, resolve the returned ticket to system
or local memory or cancel it, then retry the relevant work. Tickets
are local to the issuing context. Automatic policies service misses
on the same lease during host transfers and queue programs.
`prefer_local` and `prefer_system` try the other domain on a reservation
quota error. Aggregate device exhaustion is terminal. Prefetch always
uses its explicit domain.

Synchronous driver failures carry a negative errno in `DriverError`
and a runtime status in `Error::code`. Driver operations with multiple
requests can commit a prefix. Check `progress().completed` for bytes
completed and `progress().guard` for the last transfer version. This
guard is the VM revision for mapped transfers and the data version
for direct transfers. Optional expected versions on region operations
always name the underlying data. A failed host download never returns
a partial vector. Direct writes can be visible before an error. Host
traffic counters track successful upload and download chunks. Fill,
residency changes and queue traffic have separate driver accounting.

### Recording and dispatch

[Encoder](../../sw/runtime_b2/include/aigpu/drm_program.hpp) uses
physical lane numbers. Record up to 256 wire commands per reserved
lane. `finish` creates an independent program snapshot. Contiguous
copy splits at the wire count limit and copies backwards for an
overlapping higher destination in the same object. Pitched blits
require nonintersecting envelopes and can collapse contiguous rows
and planes. `fill64` writes a little-endian word and doubles the
initialized prefix by copying within the destination. This needs a
word-aligned address. Signals and waits use exactly one aligned word.
A caller orders conflicting accesses across lanes with explicit
signals and waits. Reinitialize flags as needed before another run.

`expect` guards an object version before dispatch. Each run checks all
guards, stages private rings against the current VM revision, publishes
all lanes and steps them synchronously under the lease lock. Each
sweep allows up to 64 attempts. The budget caps sweeps and automatic
fault resolutions independently. The cookie is copied onto the wire
for diagnostics. `Report` includes the aggregate and per-lane prefix
and, where available, the next unretired command. Its `check()` throws
on failure. An unsatisfied wait with no issuer able to make progress
returns `-EINPROGRESS`, a manual miss `-EAGAIN` and a spent budget
`-ETIMEDOUT`. Rings are torn down on every exit. A failed run may have
retired commands and left a pending fault on the lease. A new run
starts at the beginning. Costs count one read per wait. Reports
include additional attempts.

### Runtime graph and native staging

`Bridge` emits host commands in an exclusive ordering domain shared by
all bridges for one lease. Bind a lease to one host context at a time.
That association lasts while the domain has live owners including
recorded commands. Queue program profiles use the precomputed byte
cost. Direct synchronous lease calls take the same execution mutex
but still require caller ordering with pending work. An asynchronous
download stages ordinary host output and publishes it only on success.
A failed driver write can retain its committed prefix. The scheduler
maps a thrown timeout to `callback_failed` to distinguish an executed
failure from an outstanding wait.

[NativeRoute](../../sw/runtime_b2/include/aigpu/drm_native.hpp)
connects an existing driver bridge and native bridge in one host
context. Supply an active host pool buffer and a slot count. The plan
copies packed driver bytes to or from a native rectangle, preserving
native padding. It uses whole planes when possible, then rows, then
row fragments. Each piece has a source download and destination
upload. Edges serialize each endpoint and protect scratch slot reuse.
The final upload is the completion node. Use `append` to extend a graph
or `compile` for a standalone transfer. The graph must fit 4096 nodes
and its launch must fit the scheduler admission limits. Keep external
writers out of the operands and staging area. A failure can leave
earlier pieces committed. This is explicit host staging without DMA
sharing, a new dispatcher context or a host fallback for native work.

To exercise the optional native route, point the test at matching
prebuilt RV64 `aigpu-b2-tile` libraries. It uses a single SimX device
and the affine kernel from the native tests. The graph covers software
queue preparation, staged transfers, RV64 computation, software queue
postprocessing and readback. The bank model checks functional results.

```sh
make -j1 -C tests/runtime_b2/drm_native check-native \
  VORTEX_RT_LIB="$PWD/sw/runtime" VORTEX_KN_PATH="$PWD/sw/kernel"
```

### Managed cache and pressure

[PageCache](../../sw/runtime_b2/include/aigpu/drm_cache.hpp) shares
its lease's execution lock and fault policy. It uses the driver
[page tier and working-set service](b2_driver.md). The standard
`tests/runtime_b2/drm check` target includes the following API. Put
the runtime include directory first as above. Both the driver queue
and tier clients include the driver's own memory declarations directly.

`enable` selects `FaultPolicy::working_set` for all handles to the
lease. Every automatic service attempts to establish *all* missing
pages of the pending transfer, with a maximum of 32 distinct managed
pages including those already resident. The driver protects the
complete operand set from eviction while planning. It commits the
placement or leaves the miss pending. The original transfer still
needs to execute and may fail independently.

* An explicit domain requests system or local memory. Omit it to use
  each page's preferred domain, defaulting to system memory.
  `fallback` allows an assignment in the other domain.
* The default forbids eviction. Supply `Reclaim{}` to allow displacement
  of non-retained pages. Narrow the set by priority ceiling, maximum
  access stamp and clean-only policy. Saved contents still consume
  private backing capacity. A ticket can remain unserviceable due to
  reservation, device or backing limits. Cancel or retry deliberately.
* `Lease::set_policy` can suspend automatic service without losing those
  rules. In manual mode, pass `*lease.fault()` for a pending miss to
  `preview` and then `service`. Both verify the observed fault. A
  preview neither consumes the ticket nor reserves its proposed pages.
  A later commit uses the current state.
* `PageCache::history(cursor)` returns the retained records after that
  cursor in ascending order. Start at zero. Save the returned cursor
  for the next query. The 128-entry journal reports skipped records in
  `lost`. If the sequence reaches UINT64_MAX, further commits set
  `saturated` and leave the journal intact. Successful service records
  count assignments, deviations, saved and restored pages and backing
  bytes. Failed attempts record the negative errno and ticket. Previews
  and rejected stale tickets create no records. `statistics` counts
  service attempts only. `info` gives the current driver accounting
  across all operations.

Use `advise` and `evict` with whole managed pages, allowing a final
partial page through the end of the allocation. Explicit eviction
preserves bytes. Discard destroys them. A `Pressure` query with
`preview` proposes victims in order, subject to the requested domain,
minimum and limit. `trim` makes a fresh selection and commits it.
Explicit range operations may commit several driver requests. Check
the exception's progress when resuming.

`survey` merges an arbitrary list of page ranges by backing object,
including overlapping virtual aliases. It returns a sorted snapshot
without keeping allocations or mappings alive. `locate` takes an
object handle and byte offset. `totals` counts physical capacities in
whole pages, logical bytes without end padding and encoded bytes by
actual length. `retained_bytes` counts only resident retained pages.
`candidates` ranks eligible pages from the snapshot using the same
priority, stamp, dirty bit, object and offset order as the driver.
The driver can choose other pages outside this survey. Use `since` on
a later survey of the same lease to compare the shared page set and
count additions and removals separately. A changed object version
affects every observed page of that object. It says nothing about
which bytes changed.

### Page-bounded transfers and software queue batches

In working-set mode the adapter splits unaligned managed reads and
writes at the first inline payload boundary. The remaining driver
chunks stay within one page each. This supports a one-page resident
quota even for a range starting on the last byte of a page.

Use `PageCache::fill` when the entire destination may exceed the
resident quota. A one-, two-, four-, eight- or sixteen-byte pattern
repeats from the first requested byte. The length must be a multiple
of the width. A page boundary may fall inside a repetition. Independent
commits preserve its phase. A failed fill reports its confirmed prefix.
In contrast, `Region::fill` asks the driver to fill the whole range in
one request. `CacheBridge` records advice, eviction, pressure and paged
fill commands in the same ordering domain as `Bridge`. It takes a copy
of the pattern at recording time.

[PageMove](../../sw/runtime_b2/include/aigpu/drm_page_move.hpp)
constructs a queue plan for mapped operands on one lease. It counts
distinct managed backing pages per packet even if a page is already
resident. The page count excludes ordinary system and local
allocations, and counts shared backing only once. Choose a limit from
one to 32. Set independent bounds for bytes per packet (up to 262144)
and total commands (up to 65536). The geometric bounds allow planning
without live placement. They cannot guarantee service under a given
set of domain quotas, page advice and pressure rules.

* Linear copies choose the largest admissible prefix of each remaining
  range, or suffix for overlapping copies toward higher offsets.
  Aliases compare by backing offsets even at unrelated virtual addresses.
* Pitched blits require disjoint envelopes. Contiguous rows or planes
  can share a packet.
* A `fill64` targets aligned whole words. Each bounded slab receives a
  fresh signal. Later copies read only initialized words in the slab.

Inspect the plan with `cost` and `packet`. Packet offsets are relative
to the supplied regions. Encode the entire plan into an existing lane
if it fits, or use `batches` for a sequence of programs of at most 256
packets each. Synchronous `run` holds the lease lock across programs.
The sweep and automatic fault budgets apply independently to each.
A failed report identifies the completed programs and includes any
retired prefix in the failed program. Earlier writes remain visible.
Do not restart an overlapping move from its beginning after partial
completion. Use a separate source snapshot for recoverable transfers.

`append` records one chained graph node per program. `compile` prepares
a standalone executable. Keep other writers and synchronous lease
operations out of the entire graph execution. Graph admission limits
apply separately from the packet limits.

The following `paged.cpp` copies six pages with only one system page
and one local page available. Link as for `bridge.cpp` above.

```cpp
#include <aigpu/drm_page_move.hpp>
#include <cassert>

int main() {
  using namespace aigpu::b2::drm;
  constexpr std::size_t page = DRM_AIGPU_PAGE_BYTES;
  auto device = MockDevice::create({15, 15, 3, 255, 1ULL << 26, 1ULL << 25}, 4);
  auto lease = device.open(100).reserve({0, 1, page, page, 1, AG_ANY_SLICE});
  PageCache cache(lease);
  cache.enable({{}, Reclaim{}, true});
  auto src = lease.allocate(6 * page, Domain::managed).map();
  auto dst = lease.allocate(src.size(), Domain::managed).map();
  auto before = cache.survey({src, dst});
  const unsigned char pattern[] = {0x1a, 0x2b};
  cache.fill(src, pattern, sizeof(pattern));
  auto move = PageMove::copy(dst, src, {2});
  assert(move.cost().peak_pages == 2);
  auto report = move.batches(0, 2).run();
  report.check();
  assert(report.complete == 3 && report.retired == 6);
  auto bytes = dst.read();
  for (std::size_t i = 0; i < bytes.size(); ++i) {
    assert(bytes[i] == pattern[i % sizeof(pattern)]);
  }
  auto after = cache.survey({dst, src});
  assert(after.totals().saved_bytes == 10 * page);
  assert(after.since(before).moves(Location::absent, Location::saved) == 10);
  device.audit();
}
```

The optional `drm_native check-native` test also runs a graph with
twelve managed pages and two resident pages. Two software queue
programs prepare the input. The native route stages 3200 unsigned
32-bit elements, runs one RV64 affine kernel and returns the output
to the driver. Explicit eviction and readback check restoration
against every expected byte. The test uses the same existing SimX
device for the other native route cases.

## Sparse checkpoints and migration

[Checkpoint](../../sw/runtime_b2/include/aigpu/drm_checkpoint.hpp)
captures named allocations and views of one software DRM lease.
It uses [non-faulting page images](b2_driver.md#non-faulting-page-images)
under the lease mutex. A saved page need never become resident in
the source context. Capture also works with an unresolved fault
ticket and leaves it pending. The standalone `inspect` method reads
a selected range through the same path. This is object-relative
inspection even when the selected region happens to be mapped.

Every distinct backing allocation must have at least one complete
logical view among the supplied bindings. Name each view uniquely
using 1 to 63 ASCII letters, digits, underscores, periods or hyphens.
A period or hyphen cannot be first. Nonzero binding guards check
the backing object's data version. A capture keeps no lease, queue,
mapping, scheduler or device alive. Use an ordered journal command
or wait for relevant enqueued work before synchronous capture.

An image preserves allocation boundaries, logical lengths, sealing,
bytes, managed page locations and advice. It saves each referenced
mapping once, including its base address and access mode. The
binding table names direct and virtual slices and can include
distinct aliases. The image omits unrelated objects and mappings,
source identities, versions, transfer counters, marks, stamps,
fault tickets, pending operations and history. Restoring data
initializes new versions and normal driver counters. Queue execution
or other application state must be reconstructed separately.

### Restoring to a fresh lease

Request an explicit reservation through a File. The placement modes
give three ways to use the target's capacity.

- `exact` preserves domains and resident, saved and uncommitted states.
- `system` places fixed LOCAL objects and LOCAL-resident managed pages
  in SYSTEM memory and changes LOCAL preferences to SYSTEM.
- `cold` saves all committed managed pages. This can exceed the
  backing limits even when the source state fits.

Use `totals(policy)` to estimate the rounded costs, including saved
payload bytes and total mapped bytes. Retained bytes count resident
pages carrying RETAIN. A target with saved pages also needs a single
resident page available during staging. The restore stages these
pages first, one at a time, then allocates the final fixed storage
and materializes managed residency. Advice and marks are finalized
before sealing and mapping. The resulting lease uses the requested
fault policy with default working-set rules. Configure PageCache
explicitly for eviction.

Restore preserves recorded virtual addresses by default. The optional
relocation window instead places each entire mapping independently in
order of first reference by sorted name. As with Region::map, its
guards apply while selecting each gap. Byte payloads are opaque.
Relocation does not rewrite pointers embedded in a payload.

Readback is enabled by default. It verifies all restored pages and
their locations, advice, marks, domains and protection before returning
the new lease and views. A caller can opt out when the receiver lacks
PAGE_IMAGE. Logical accounting is checked either way. A failed
restore drops all unpublished objects, mappings and the fresh lease
through the ordinary cleanup path. The file can still observe events,
consumed identifiers and cleanup failures after device loss.

### Portable archive format

The canonical wire format uses little-endian unsigned integers and
unchanged payload bytes. The first eight bytes are `AIGPUMEM` for
a complete image or `AIGPUDLT` for a delta. Both start with a 32-byte
header and end with an IEEE CRC-32 over all previous bytes. The CRC
detects accidental damage. Only exchange data over a trusted channel.
It does not authenticate a sender or protect confidential contents.

| Offset | Width | Meaning |
|---|---|---|
| 8 | 2 | Format version 1 |
| 10 | 2 | Header size 32 |
| 12 | 4 | Total length including checksum |
| 16 | 4 | Object count or delta base CRC |
| 20 | 4 | Mapping count or delta result CRC |
| 24 | 4 | Binding count or total pages in the delta base |
| 28 | 4 | Page count or number of modified pages |

In complete images the tables appear in the following order. All
reserved bytes are zero. Booleans use zero or one.

1. An object record uses four bytes for the logical length, one
   for the Domain ordinal, one for the sealed bit and two reserved.
2. A mapping record uses four bytes for the zero-based object index,
   one for writability, three reserved and eight for the base address.
3. A binding uses four bytes for its object, two for a one-based
   mapping or zero for direct, two for name length, four each for
   object-relative offset and logical length, followed by the name
   bytes. Bindings are strictly ordered by name. The order of first
   use determines the object and mapping indices.
4. Visit pages in object order, then increasing offset. Each page
   begins with one byte each for the Location ordinal, priority,
   preferred driver domain or zero, and RETAIN bit. A payload follows
   with eight-byte literal and repeated masks in that order, a
   four-byte length and just that many canonical line bytes. Final
   page padding must decode to zeros.

A delta requires the same layout, aliases, addresses, protections
and names. Each selected page stores its four-byte ordinal, one
mask byte, three reserved bytes, then the four metadata bytes from
the page record. Bit 0 replaces the payload with the immediately
following encoded block, bit 1 replaces advice, and bit 2 replaces
location. Clear metadata fields not selected by the mask. Page
indices increase strictly. Applying checks the base, rejects
unchanged fields marked as replacements and verifies the complete
result checksum. It can reuse unchanged immutable payloads from the
base. Layout changes require a complete image.

Hard limits are 64 objects, 128 mappings, 1024 bindings, 16 MiB per
object, 96 MiB rounded storage and 128 MiB per serialized record.
`ImageLimits` can lower storage, binding and record limits. A limit
on record bytes excludes temporary buffers, decoded structures,
retained aliases and the application's own inputs. Applying a delta
checks the bounds for the base, patch and result. A stream load reads
exactly one record. Buffer decoding requires an exact extent.

### Bounded history and graph capture

[Journal](../../sw/runtime_b2/include/aigpu/drm_journal.hpp) stores
full or incremental records in host memory. Each append must fit the
retention byte ceiling as a complete image. The journal selects a
smaller delta where possible up to the configured depth. Eviction
removes a full checkpoint with all its dependents. A new checkpoint
becomes independent if its base would be evicted. `compact` promotes
a chosen revision to a full checkpoint and forgets older entries
without renumbering the suffix. The byte ceiling counts only retained
wire records. Decoding and concurrent readers can hold additional
temporary storage.

A latest number of zero means empty. Reading revision zero selects
the latest available record. Supplying an expected latest revision
to a writer also permits zero, requiring an empty journal. Concurrent
publication can return busy. Readers hold immutable copies of the
selected history, so eviction does not invalidate an in-progress
read. Graph capture appends at dispatch, sharing the ordering domain
of the bridge. Its transfer profile counts rounded backing bytes once
per distinct object. Preceding work can commit even if a later
capture fails.

```cpp
#include <aigpu/drm_journal.hpp>
#include <cassert>
#include <sstream>

int main() {
  using namespace aigpu::b2::drm;
  drm_aigpu_resources resources{15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  auto src = MockDevice::create(resources, 4).open(7);
  auto dst = MockDevice::create(resources, 4).open(9);
  ag_placement reservation{0, 0, 0, 4096, 1, AG_ANY_SLICE};
  auto lease = src.reserve(reservation);
  auto value = lease.allocate(8192, Domain::managed).map();
  auto first = value.slice(0, 4096);
  first.prefetch(Domain::system);
  std::uint8_t pattern = 42;
  first.fill(&pattern, 1);
  PageCache(lease).evict(first);
  Journal journal;
  journal.append(Checkpoint::capture(lease, {{"state", value}}), 0);
  std::stringstream archive;
  journal.read().save(archive);
  auto restored = Checkpoint::load(archive).restore(dst, reservation);
  assert(!restored.lease().memory().system_bytes);
  auto copy = restored.at("state");
  assert(copy.address() == value.address());
  auto bytes = Checkpoint::inspect(copy);
  assert(bytes.front() == 42 && !bytes.back());
}
```

Run the host, ABI and SimX commands from the DRM integration sections
after reconfiguring. The live migration example runs affine kernels
on the shared RV64 SimX device around an archive transfer between two
fresh software PCI models. It owns no physical accelerator state and
makes no live-migration, hardware isolation or throughput claim.

## C17 software DRM client

The optional `libaigpu_drm.so` bundles the host runtime and software
DRM model. Choose this one library for the process. It exports the
host C API with the same symbol versions plus the interfaces below.
All use the same object registry. No kernel module, device node, native
runtime or external board is involved. The software model is useful
for host integration and fault recovery tests.

| Header | Operations |
| --- | --- |
| [drm_client.h](../../sw/runtime_b2/include/aigpu/drm_client.h) | PCI model, file ownership, inventory, health, leases, private memory, mappings and I/O |
| [drm_policy.h](../../sw/runtime_b2/include/aigpu/drm_policy.h) | Working-set rules, eviction, service logs and page surveys |
| [drm_program.h](../../sw/runtime_b2/include/aigpu/drm_program.h) | Queue programs, scheduling reports, page packets and host commands |
| [drm_image.h](../../sw/runtime_b2/include/aigpu/drm_image.h) | Checkpoints, restoration, incremental archives and shared journals |

Use the configured build tree. Put the runtime include directory
first so `aigpu/memory.h` resolves to the host runtime. Driver
dependencies include their own memory declarations by relative path.

```sh
make -j1 -C tests/runtime_b2/drm_api check
lib=$PWD/sw/runtime_b2/drm_api/obj/release
cc -std=c17 -Wall -Wextra -Wpedantic -Werror -pthread \
  -I"$VORTEX_HOME/sw/runtime_b2/include" -I"$VORTEX_HOME/sw/driver/aigpu_drm/include" \
  sample.c -L"$lib" -Wl,-rpath,"$lib" -laigpu_drm -o sample
./sample
```

The following example writes an eight-page allocation with a one-page
resident quota, records it from a host stream, closes the original
objects and reads the first bytes from the host checkpoint.

```c
#include <aigpu/drm_image.h>
#include <stdio.h>
#include <stdlib.h>

static void check(aigpuResult code) {
  if (code != AIGPU_SUCCESS) {
    fprintf(stderr, "%s\n", aigpuLastError());
    exit(1);
  }
}

int main(void) {
  struct drm_aigpu_resources capacity = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct ag_placement quota = {0, 0, 0, 4096, 1, AG_ANY_SLICE};
  struct drm_aigpu_service_policy policy = {.flags = DRM_AIGPU_SERVICE_EVICT};
  aigpuDrmBoard board;
  aigpuDrmFile file;
  aigpuDrmLease lease;
  aigpuDrmRegion data;
  check(aigpuDrmBoardCreate(&capacity, 4, NULL, &board));
  check(aigpuDrmBoardOpen(board, 42, 0, &file));
  check(aigpuDrmLeaseCreate(file, &quota, AIGPU_DRM_FAULT_MANUAL, &lease));
  check(aigpuDrmCacheEnable(lease, &policy));
  check(aigpuDrmAllocate(lease, 32768, DRM_AIGPU_DOMAIN_MANAGED, &data));
  const unsigned char word[] = {17, 19};
  check(aigpuDrmCacheFill(lease, data, word, 2, 0));

  aigpuContext context;
  aigpuStream stream;
  aigpuDrmBridge bridge;
  aigpuDrmJournal journal;
  aigpuCommand command;
  aigpuTicket ticket;
  aigpuDrmBinding binding = {"hidden", data, 0};
  check(aigpuContextCreateHost(NULL, &context));
  check(aigpuStreamCreate(context, AIGPU_PRIORITY_NORMAL, &stream));
  check(aigpuDrmBridgeCreate(stream, lease, &bridge));
  check(aigpuDrmJournalCreate(NULL, &journal));
  check(aigpuDrmCommandCapture(bridge, journal, 1, &binding, NULL, &command));
  check(aigpuStreamSubmit(stream, command, 0, NULL, &ticket));
  check(aigpuRelease(command));
  check(aigpuRelease(bridge));
  check(aigpuRelease(data));
  check(aigpuRelease(lease));
  check(aigpuRelease(file));
  check(aigpuRelease(board));
  check(aigpuTicketWait(ticket, AIGPU_WAIT_FOREVER, NULL));
  check(aigpuRelease(ticket));
  check(aigpuRelease(stream));
  check(aigpuRelease(context));

  aigpuDrmImage image;
  unsigned char bytes[2];
  check(aigpuDrmJournalRead(journal, 0, &image));
  check(aigpuRelease(journal));
  check(aigpuDrmImageRead(image, "hidden", 0, bytes, sizeof(bytes)));
  check(aigpuRelease(image));
  return bytes[0] == 17 && bytes[1] == 19 ? 0 : 1;
}
```

### Ownership and errors

The handle, callback, graph and worker rules of the host C interface
apply. A successful handle output owns one reference. Every region
retains its lease and mapping. Programs pin operands at creation.
Commands and graphs retain all referenced objects. Arrays, bindings,
expected revision pointers and pattern bytes are copied or consumed
during the API call. Caller-owned memory must be valid for its stated
type and extent, with outputs disjoint from inputs and one another.
Use `aigpuHandleType` to inspect a live handle and `aigpuRetain` when
another owner needs to release a separate reference.

Invalid arguments and driver failures return the host status codes.
Read `aigpuLastError()` for the thread's diagnostic. Synchronous
driver exceptions also populate `aigpuDrmLastFailure()` with negative
errno, confirmed transfer bytes and the last guard. For a mapped
transfer the progress guard is a VM revision. For direct transfers
it is a data version. The next DRM operation returning an
`aigpuResult` replaces the record on that thread. A worker failure
appears on its ticket. Use program and batch report handles to
inspect explicit synchronous dispatches even after a backend error.
Pass the returned report to `aigpuDrmReportCheck` or
`aigpuDrmBatchCheck` to convert execution failure to a status.

Zero-initialize descriptors. Fill the requested fields only. Scripts
and survey submissions accept up to 65,536 entries before per-lane,
page, recording and memory limits. Use checkpoint names of
1–63 ASCII letters, digits and underscores, with dots and hyphens
allowed after the first character. Archives, logs, immutable point-in-time
surveys and reclamation ordering follow the corresponding C++ rules.
Size queries for encoded data and reclaim candidates accept NULL and
zero capacity. On a short destination the required count is returned
without writing a prefix. Save a journal record handle first so both
size and data refer to the same revision through concurrent pruning.

### Python software board client

The [aigpu_drm package](../../sw/runtime_b2/python/aigpu_drm) uses
the configured C17 bridge directly through ctypes. It requires Linux
LP64 and Python 3.10 or newer. Pass the DSO path explicitly to
`Runtime`. It checks both API versions and resolves typed symbols at
load. No board exists until `Runtime.mock()` creates an in-process
PCI model. Identities, fault reports and health data belong to that
model. The package never opens device nodes. A host stream schedules
software commands and supplies staging buffers. This client does not
run RV64 code or establish a physical accelerator timing result.

From the configured build root, with `VORTEX_HOME` pointing at the
source checkout, build and test the client with the C toolchain.

```sh
make -j1 -C tests/runtime_b2/drm_api check
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export PYTHONPATH="$VORTEX_HOME/sw/runtime_b2/python"
python3 -B -W error -X faulthandler -m unittest discover \
  -s "$VORTEX_HOME/tests/runtime_b2/drm_python" -v
```

The suite compiles size, alignment, field offset and field width
assertions against the public headers for all 78 ctypes structures.
It exercises the real model and registry, including concurrent
close during reads, competing checkpoint writers, reservation loss
after reset, thermal hysteresis, ECC quarantine and stale recovery.

This example moves data through three resident pages, replays page
packets through the host graph scheduler and captures a sparse image
after the graph finishes. The restored view aliases the same bytes
within a new allocation on an independent lease.

```python
import os
from contextlib import ExitStack
import aigpu_drm as d

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
page = d.PAGE_BYTES
with ExitStack() as stack:
    own = stack.enter_context
    board = own(runtime.mock())
    file = own(board.open(uid=42))
    lease = own(file.reserve(d.Quota(local_bytes=0, system_bytes=3 * page)))
    cache = own(lease.cache())
    cache.enable(d.WorkingSet(eviction=d.Reclaim()))
    region = own(lease.allocate(8 * page, d.Domain.MANAGED, mapped=True))
    cache.fill(region, b"abcd")
    assert cache.info().saved_bytes == 5 * page

    source = own(region.slice(0, 4 * page))
    target = own(region.slice(4 * page))
    cache.fill(source, b"test")
    move = own(d.Instruction.copy(target, source).plan(d.PacketLimits(pages=2)))
    batches = own(move.batches(lease.reservation.lanes[0], packets=2))
    host = own(runtime.host(workers=2))
    stream = own(host.stream())
    bridge = own(stream.bridge(lease))
    program = own(batches.compile(bridge))
    run = own(program.launch(stream))
    journal = own(runtime.journal())
    capture = own(journal.command(bridge, {"storage": region, "tail": target}, expected=0))
    complete = own(run.completion())
    ticket = own(stream.submit(capture, after=[complete]))
    ticket.wait()
    image = own(journal.read())
    assert image.read("tail") == b"test" * page
    wire = image.encode()
    decoded = own(runtime.image(wire))
    restored = own(decoded.restore(file, storage=d.Storage.COLD))
    view = own(restored.at("tail"))
    assert view.inspect() == image.read("tail")
    board.audit()
```

Each handle supports `close()`, a context manager and `retain()`.
Retaining creates an independent owner. Closing a reference multiple
times is harmless. An operation takes temporary references to its
operands through native dispatch. Closing a shared Python object can
prevent an operation from starting. It cannot revoke work the runtime
already retained. Keep the host context open during submission.
`Context.shutdown()` stops admission and drains all streams.
`Context.close()` releases only that owner. Use a single runtime DSO
per process, and use one `Runtime` instance for all related objects.
Handles cannot be pickled or used in a fork child. Start a fresh
interpreter for each worker and exchange archives as bytes.

Upload inputs must expose a C-contiguous byte or plain numeric
buffer. Structured, object and pointer formats are rejected.
The caller must keep that buffer stable while the
client copies it. Reads return independent bytes. Names reject NULs
and follow the checkpoint grammar above. Use the enum classes for
policies, domains and permissions. Integer arguments are checked
before conversion to the native width. Booleans are accepted only
for boolean fields. Returned ctypes statistics are detached copies.
Modifying a field of a statistics record cannot change native state.

`DriverError.status` gives the host result. For a synchronous driver
exception, `DriverError.progress` also carries the negative errno,
confirmed byte count and guard. Inspect `Cache.fault()` after a
stopped transfer. Servicing that ticket does not retry the original
work. On a partial write, take account of the confirmed prefix and
new version before proceeding. `Program.run()` and `Batches.run()`
return reports even for failed dispatches. Call `report.check()`
and inspect `report.info` or the individual lane and program receipts.

For asynchronous work, `Ticket.query()` returns a status snapshot.
`Ticket.wait()` raises `ExecutionError` on failure or timeout, with
the root cause and job ID in `completion`. A timeout leaves the
underlying job alone. Read a terminal ticket's `message()` for the
worker diagnostic. Only call `Stream.reset()` after handling the
failed chain. Graph plans and journal records are snapshots. A
successful executable update changes the generation seen by new
launches. Prior runs and forks retain the commands they captured.

### NumPy views on software board storage

The optional `aigpu_drm.tensor` package uses the Python client above.
It requires NumPy. Install `ml_dtypes` for numeric BF16, E4M3FN and
E5M2 arrays. Unsigned raw element transfers and archive inspection
also work without that package. Every transfer uses a software lease.
No Python array aliases driver memory.

From the configured build root with the source directory in
`VORTEX_HOME`, run the tensor checks with the same DSO as above.

```sh
export AIGPU_DRM_LIB="$PWD/sw/runtime_b2/drm_api/obj/release/libaigpu_drm.so"
export PYTHONPATH="$VORTEX_HOME/sw/runtime_b2/python"
python3 -B -W error -m unittest discover -s "$VORTEX_HOME/tests/runtime_b2/drm_tensor" -v
```

Set `AIGPU_TEST_ML_DTYPES=1` when the optional numeric types are
installed. The following example sends two independent arrays through
one graph and reads the first snapshot back from a cold restoration.

```python
from contextlib import ExitStack
import os
import numpy as np
import aigpu_drm as d
from aigpu_drm.tensor import Bundle, CopyPlan, History, Pipeline, Tensor

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
with ExitStack() as stack:
    own = stack.enter_context
    board = own(runtime.mock())
    file = own(board.open(uid=25))
    lease = own(file.reserve(policy=d.FaultPolicy.PREFER_SYSTEM))
    source = own(Tensor.empty(lease, (6, 4), "float32"))
    transposed = own(source.transpose())
    target = own(Tensor.empty(lease, (4, 6), "float32", domain=d.Domain.MANAGED))
    bundle = own(Bundle(lease, {"target": target}))
    log = own(History(runtime, bundle.schema))
    host = own(runtime.host(workers=2))
    stream = own(host.stream())
    bridge = own(stream.bridge(lease))
    copy = own(CopyPlan(lease, target, transposed))
    capture = own(log.command(bridge, bundle))
    flow = own(Pipeline(runtime, host, lease, [copy, capture],
                        inputs={"x": source}, outputs={"y": target}))
    data = np.arange(24, dtype=np.float32).reshape(6, 4)
    first = own(flow.submit({"x": data}))
    second = own(flow.submit({"x": data + 1}))
    np.testing.assert_array_equal(second.arrays()["y"], (data + 1).T)
    np.testing.assert_array_equal(first.arrays()["y"], data.T)
    saved = own(log.read(1))
    restored = own(saved.restore(file, storage=d.Storage.COLD))
    cold = own(restored.at("target"))
    np.testing.assert_array_equal(cold.inspect(), data.T)
    board.audit()
```

`Layout` uses positive dimensions, signed byte strides and a byte
offset within a region. A scalar has no dimensions. Each element is
naturally aligned. The half-open bounding range must stay inside the
supplied region. Up to 16 axes are supported. Slices reject empty
results. Transpose, axis moves, diagonals, broadcast, reversed axes
and sliding windows retain storage. Reshape requires row-major
contiguity. The inexpensive `unique` check is sufficient for writes
but conservative for interleaved views. `Footprint` computes the
exact union of occupied intervals within a configured expansion
budget. All writes require distinct element locations.

`Tensor.read()` follows the fault policy. `inspect()` reads the
backing data and leaves page residency alone. `bits=True` selects
unsigned raw elements of the corresponding width, with 16-byte
opaque records for complex128. Array transfers check shape and
dtype without implicit casts. Synchronous transfers visit occupied
runs in physical address order. They guard the backing version across
runs. A write splits an unaligned leading fragment at the 1024-byte
inline boundary. Each subsequent successful native packet advances
the version once under either paging policy. A failed upload can
leave a prefix in storage. `TransferError.completed` gives the number
of confirmed bytes across runs. `offset` identifies the first missing
byte relative to the tensor's storage. A failed `read_into` leaves the
host destination intact.

`Tensor.survey` snapshots touched managed pages. A subregion starting
or ending within a selected page can require a containing `backing`
region to authorize the whole page. Use `page_regions()` as a context
manager to borrow the selected ranges for cache advice. One page can
also contain elements of other views.

### Tensor queues and staged graphs

`CopyPlan` uses the page packet planner. It factors signed offsets
into contiguous spans and at most two pitched dimensions per box,
choosing a pair with the largest legal row count. A linear overlap
uses the driver's memmove order. Disjoint elements with overlapping
envelopes use separate linear copies. Other in-place transforms
require an explicit disjoint contiguous scratch tensor. Both legs
consume the same command and program budgets. All operands must be
mapped in the same lease. Programs own their references. A failed
run stops before the next box, and `CopyError.receipt` includes
retirements within the failed box. Each box dispatch has its own
lease lock. Synchronize external writers for the entire transfer.

`Pipeline` places named host inputs and outputs in separate packed
scheduler buffers around a sequence of queue plans or host commands.
Port names are sorted, and upload views must occupy disjoint bytes.
A private FIFO stream orders all pushes, body nodes and pulls. The
same graph may be submitted concurrently through retained pipeline
owners. Each submission snapshots the input bytes before admission,
and a completed invocation owns its independent readback. Keep the
host context open while scheduling. Explicit `after` tickets gate
graph work. They do not delay the private staging copy. External
streams and direct accesses need their own synchronization.

A rejected graph can leave private input staging enqueued. If final
readback admission fails after the graph launches, `ReadbackError.graph`
retains the admitted invocation for inspection. Its output mapping
is empty. An asynchronous fault is sticky on the pipeline stream.
Inspect the invocation, drain the failed chain, resolve the cause
and call `reset()` before resuming. No failed schedule is silently
replayed. `Invocation.profile()` reports graph nodes on the host
scheduler clock and excludes staging injection and the final readback.

### Typed state and optimistic updates

A `Bundle` owns named tensors in one lease. Each exported field binds
its complete storage region to the corresponding layout. A native
checkpoint needs at least one full allocation view of each object.
Capture includes all bytes of those allocations, including elements
outside the selected views. Use dedicated storage for data that
will be exported. `PackingPlan` places many arrays in shared slabs
in ASCII name order, respecting both element alignment and requested
padding. Gaps are initialized to zero. `Packing(seal=True)` seals the
slabs before publication. A storage version is shared across aliases,
including packed fields in the same slab.

`Bundle.snapshot` captures all fields under one lease lock.
`Snapshot.restore` uses a fresh reservation, with optional relocation
or cold placement. Aliases and mapping permissions survive. A typed
`Change` requires the same schema, compatible native layout and an
exact base checksum. `History` wraps the bounded native journal.
`export` returns a full or delta record with native revision metadata.
The journal counts native bytes. The outer envelope belongs to the
caller. `edit` restores an isolated revision. `commit` publishes its
snapshot only while the original revision is still current. A stale
or abandoned edit leaves history intact. A caller retaining a tensor
from the checkout can keep using that independent allocation.

The envelope begins with a 24-byte little-endian header. The magic
is `AGTENSOR`, followed by version 1 and kind 1 for an image or 2 for
a delta, each one byte. A 16-bit field count and 32-bit table length,
native archive length and zero reserved word complete the header.
Fields follow in strict ASCII name order. Each starts with one byte
each for name length, scalar tag, rank and zero flags, then an
unsigned 64-bit byte offset. The name has no terminator. Each axis
pairs an unsigned 32-bit extent with a signed 64-bit byte stride.
The scalar tags in `tensor/wire.py` are independent of Python enum
ordering. Exactly one native archive follows the table. A trailing
little-endian CRC-32 covers every preceding byte. Both checksums
detect accidental corruption and provide no authentication. Parsing
bounds counts and lengths before variable-sized reads. Materializing
all arrays has a separate aggregate byte limit to account for aliases.

## File-backed tensor histories on Linux

The optional `aigpu_drm.store` package keeps a bounded sequence of typed
checkpoints in a private local directory. It uses the same software
board and NumPy bindings as the tensor example. The CLI reads the
archives offline with the configured native library. No board is
needed to inspect a stored image.

Run the following with `PYTHONPATH`, `AIGPU_DRM_LIB` and `VORTEX_HOME`
from the tensor setup above.

```sh
OPENBLAS_NUM_THREADS=1 python3 -B -W error -m unittest discover \
  -s "$VORTEX_HOME/tests/runtime_b2/drm_store"
python3 -B - <<'PY'
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import aigpu_drm as d
from aigpu_drm.store import Policy, Store
from aigpu_drm.tensor import Bundle

runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
with TemporaryDirectory() as temp, runtime.mock() as board, board.open() as file:
    db = Store.create(runtime, Path(temp) / "train", policy=Policy(entries=8))
    data = np.arange(4096, dtype=np.float32)
    with file.reserve() as lease, Bundle.from_arrays(lease, {"weights": data}) as model:
        db.capture(model, expected=0, label="initial")
    with db.checkout(file) as edit, edit.bundle() as model, model.at("weights") as weights:
        data[34] += 2
        weights.write(data)
        edit.commit(label="adjusted")
    assert db.compare("initial").fields[0].first == (34,)
    packed = BytesIO()
    db.send(packed)
    copy = Store.create(runtime, Path(temp) / "inference")
    packed.seek(0)
    copy.receive(packed)
    assert copy.audit().revisions == 2
    with copy.read("adjusted") as snapshot:
        np.testing.assert_array_equal(snapshot.read("weights"), data)
PY
```

### Publication and recovery

`Store.create` makes an exclusive directory under an existing parent.
`Store(runtime, path)` reopens it. Each operation checks the original
directory identity and holds a shared or exclusive Linux `flock` on a
fresh directory descriptor. Use a trusted local filesystem supporting
directory locks, same-directory atomic replacement and file and
directory `fsync`. Keep the directory private to cooperating processes.
The lock is advisory. All paths and binary streams must come from
trusted callers. CRC-32 detects accidental changes and does not
authenticate a source.

Revision numbers begin at 1. The selector 0 means the latest revision.
A nonempty string selects a label in the retained interval. Labels use
the checkpoint binding grammar and must be unique among the records
present when appending. A catalog generation advances on each append
and on each change to retention. A new store starts at generation 0.
An append may require an `expected` latest revision, a `generation`
or both. Mismatch raises `Conflict` under the writer lock. Snapshot
capture occurs before the lock. Supply `versions` from the live bundle
to reject intervening device writes. A checkout restores an independent
lease and commits only at its base revision. Use the same `Runtime`
instance for live handles and their store. Different processes load
their own library and reopen the directory.

For compatible snapshots the writer compares actual native archive
sizes. It uses a delta only if smaller than a full image and within the
depth limit. The retention planner selects the longest suffix satisfying
all three limits after promoting its first entry to full when necessary.
The newest image must fit by itself. `Policy.bytes` counts typed wire
payloads only. Reserve additional space for the index, staged files,
old generations and deferred cleanup. `resize` replaces a nonempty
store's policy under a generation guard. `compact` drops a prefix.
Neither reassigns a retained revision number.

The writer syncs new record files and their directory entries before
renaming the new index over `catalog.agt`. A second directory sync
confirms the commit. A sync failure after rename raises
`CommitUncertain` with the visible catalog. Inspect the directory
before deciding whether to retry. Earlier failures can leave files
outside the authoritative index. Cleanup of retired records follows
a durable commit. `Publication.deferred` names failed retirements.
`collect()` previews orphaned regular files matching the exact reserved
names. `collect(remove=True)` syncs the directory before removal.
`audit()` verifies all retained chains and reports orphan bytes.
These checks do not repair damaged archives.

`compare` reports whether the named fields have identical metadata
and whether corresponding logical values have identical bits. It
includes alias sets, strides, region extents, access permissions and
addresses. Missing fields, changed shapes and changed scalar types
are incomparable. Signed zeros, NaN payloads and optional low-precision
codes are compared without numeric conversion. The report excludes
unbound bytes and page placement. The aggregate comparison limit
counts each comparable logical field once per side, including aliases.

### History transport and offline inspection

`send` exports an inclusive range in order, retaining source numbers,
labels and catalog generation. The first exported revision expands to
a full image if it had a dependency. `receive` requires an empty store,
applies local limits and publishes once after validating the whole
chain. It rejects trailing bytes unless called with `end=False` for a
sequence of framed transfers. Both operations accept blocking binary
streams and support short transfers. Stream callbacks run under the
directory lock. Avoid reentry or simultaneous transfers that depend on
a conflicting lock. Discard a partial send on failure.

The little-endian catalog begins with `AGTCAT01`, 64-bit generation
and retention bytes, 16-bit entry and delta limits and a 32-bit count.
Each 124-byte record contains six 64-bit values for revision, publication
generation, base revision, stored bytes, expanded bytes and Unix
timestamp in nanoseconds. Two 32-bit CRC fields identify the envelope
prefix and native result for integrity checking. They are followed by
16-bit depth, 16 reserved zero bits and a 64-byte NUL-padded ASCII
label. A 32-bit CRC covers the entire preceding catalog. A stream
begins with `AGTPAK01`, a 32-bit catalog length and a zero 32-bit word,
followed by the catalog and each exact envelope in catalog order.

Use `python3 -m aigpu_drm.store --library "$AIGPU_DRM_LIB" DIRECTORY`
with one of the subcommands below. Output is JSON. Select revisions by
number or by label prefixed with `@`. Exports require a new filename
outside the store.

| Subcommand | Purpose |
|---|---|
| `create`, `list`, `audit` | Initialize, inspect the current index or replay every record |
| `show @epoch`, `compare 1 2` | Inspect metadata or compare logical states |
| `append image --expected 0` | Publish an initial typed image |
| `apply patch --expected 1` | Publish a compatible delta |
| `export file 2` | Export the full image, or use `--stored` to preserve a delta |
| `pack file`, `receive file` | Migrate a complete or selected history |
| `compact`, `resize`, `collect` | Change retention or inspect and remove deferred files |
