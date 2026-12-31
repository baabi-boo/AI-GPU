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
```

The host suites require GNU Make, a C++17 compiler, pthreads, and GNU
`timeout`. The sanitizer target also requires the corresponding compiler
runtimes. No hardware model or cross compiler runs in either suite.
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
status becomes a terminal `callback_failed` result. Callbacks must terminate and cannot rely on
waiting for another callback. Explicit close stops admission and joins all
workers. If the last context owner is destroyed from a worker callback,
the workers retain the scheduler and complete the drain independently.

An optional bounded trace ring retains completed command profiles in
completion order. `take_traces` drains the ring. Its skipped and cancelled
entries have no start timestamp, except for required cleanup on a failed
stream. Byte counts describe declared ranges. All timestamps use the host
steady clock. The ring counts overwritten entries in `QueueStats`.
