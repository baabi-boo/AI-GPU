# B2 Linux device control and PCI harness

The experimental driver in [sw/driver/aigpu_drm](../../sw/driver/aigpu_drm)
shares its PCI decoder, context and slice accounting, event journal,
memory management, software queues, sensor processing and ioctl handlers
between a Linux DRM module and an in-process mock endpoint. The adapter serializes state changes with one device
mutex. Tests inject a synthetic PCI function and invoke the same C
handlers used by the module.

The [UAPI](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_drm.h)
uses the project Apache-2.0 license. New files compiled into the
Linux kernel module offer GPL-2.0-only or Apache-2.0. The module chooses
GPL for Linux kernel exports.

## Evidence and boundaries

The PCI ID table is empty. There is no assigned hardware identifier or
qualified B2 register implementation. The synthetic identifiers used in
tests have no corresponding driver match. The mock exposes
`DRM_AIGPU_CAP_MOCK`. Its explicit UID and administrator inputs describe
test principals and perform no host credential operations. Kernel
principals use the effective UID mapped to the initial user namespace.
Administrator files require CAP_SYS_ADMIN at open and on private
ioctls and poll. A recipient with a different effective UID cannot use
a transferred descriptor for these operations.

The module build exercises compilation, symbol resolution and linking.
The controls below have live host coverage in the mock. There has been
no module load, PCI binding, hardware interrupt, data transfer to an
accelerator or hardware resource partition. The module does not enable
bus mastering. The mock VFIO surface implements read-only discovery
and simulated MSI-X masking. It neither opens a VFIO container nor
assigns a PCI device. No hardware, isolation, throughput or phase gate
is qualified by these tests.

## Build and run

From the repository root create an out-of-tree build. Set `TOOLDIR`
to the Vortex tools directory.

```sh
SRC=$PWD
mkdir -p ../build-control
cd ../build-control
"$SRC/configure" --xlen=64 --profile=aigpu-b2-tile \
  --osversion=ubuntu/focal --tooldir="$TOOLDIR"
make -j1 -C tests/driver/aigpu_drm check
make -j1 -C tests/driver/aigpu_drm check SANITIZE=address,undefined
make -j1 -C tests/driver/aigpu_drm check SANITIZE=thread
```

The host build uses Linux UAPI headers including `drm/drm.h`,
C17, C++17 and POSIX threads. The optional x86 compatibility target
checks the 32-bit struct offsets and ioctl encodings at compile time.
On x86-64 Debian with multiarch Linux headers, run

```sh
make -C tests/driver/aigpu_drm compat \
  COMPAT_CFLAGS='-m32 -isystem /usr/include/x86_64-linux-gnu'
```

For the offline module target, set `KDIR` to a prepared Linux 6.12
kernel build tree with DRM, GEM shmem helpers, PCI and MSI-X support and matching
Kbuild tools. This target copies only the needed source files to the
configured output tree. The validation build used Debian
`6.12.117+deb13-amd64` with `W=1`.

```sh
make -j1 -C sw/driver/aigpu_drm module KDIR="$KDIR"
readelf -p .modinfo sw/driver/aigpu_drm/obj/kernel/aigpu_drm.ko
```

Compile a host consumer with the generated archive.

```sh
cc -std=c17 -I"$SRC/sw/driver/aigpu_drm/include" client.c \
  sw/driver/aigpu_drm/obj/release/libaigpu_drm_mock.a -pthread -o client
./client
```

The following `client.c` reserves two queue lanes, reads the context event and
releases the reservation. It uses an ephemeral software device.

```c
#include <aigpu/control.h>
#include <assert.h>

int main(void) {
  struct drm_aigpu_resources caps = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct ag_pci_image image;
  struct ag_mock_device *device;
  struct ag_mock_file *file;
  struct ag_endpoint endpoint;
  struct ag_placement request = {
    .local_bytes = 4096, .queue_count = 2, .slice = AG_ANY_SLICE,
  };
  struct drm_aigpu_context context;
  struct ag_event_batch batch;

  assert(!ag_mock_image(&caps, &image));
  assert(!ag_mock_probe(&image, 4, &device));
  assert(!ag_mock_open(device, 100, 0, &file));
  assert(!ag_mock_endpoint(file, &endpoint));
  assert(!ag_acquire(&endpoint, &request, &context));
  assert(context.reservation.queues == 3);
  assert(!ag_events_read(&endpoint, 0, &batch));
  assert(batch.count == 1 && batch.records[0].context == context.handle);
  assert(!ag_events_ack(&endpoint, batch.cursor));
  assert(!ag_release(&endpoint, context.handle));
  assert(!ag_mock_close(file));
  assert(!ag_mock_destroy(device));
}
```

## PCI snapshot contract

`ag_pci_decode` consumes a 256-byte conventional PCI configuration,
six BAR lengths and the first 64 bytes of BAR0. The function accepts
processing accelerator endpoints with conventional PCIe and MSI-X
capabilities. It checks capability list alignment, cycles and overlap,
PCI link generation through Gen6 and negotiated lane width. A training
link reports `-EAGAIN`. BARs must be assigned, aligned nonoverlapping
memory windows. A 64-bit BAR consumes the following slot. BAR0 must be
non-prefetchable and cover at least 4096 bytes. The MSI-X table and
pending bit array must fit their own BARs, avoid each other and stay
outside the first control page.

The proposed little-endian BAR0 layout is defined in
[pci.h](../../sw/driver/aigpu_drm/include/aigpu/pci.h).

| Byte offset | Width | Field |
| --- | --- | --- |
| 0 | 32 | Magic 0x32424741 |
| 4 | 32 | Register contract version 1 |
| 8 | 32 | Page size 4096 |
| 12 | 32 | Reserved zero |
| 16, 24, 32, 40 | 64 each | Compute cluster, cache bank, memory channel and queue masks |
| 48, 56 | 64 each | Local and system byte budgets |

Every mask is nonzero. A set bit names a usable physical unit. Local
memory contains an integral number of pages per memory channel. Each
budget is nonzero, page aligned and at most 2^47 bytes. These are
proposed descriptor limits. They are independent of the user-space
runtime's logical [partition model](b2_runtime.md).

The kernel path claims PCI regions, maps the control page read-only
in the sense that it performs only register reads, negotiates up to
16 MSI-X vectors and installs threaded handlers before registering
DRM. Interrupts report a vector to administrator files. Managed
teardown releases handlers before their vectors. DRM unplug blocks
new operations before marking the shared state removed. File close
uses the retained DRM allocation and does not access the bus.

`ag_mock_vfio_reader` borrows a mock device. Its callbacks support
`VFIO_DEVICE_GET_INFO`, `VFIO_DEVICE_GET_REGION_INFO`,
`VFIO_DEVICE_GET_IRQ_INFO` and bounded reads of up to 4096 bytes.
Synthetic regions are spaced 2^48 bytes apart. BAR bytes outside
the modeled fields read as zero. `ag_vfio_capture` uses the offsets
reported by the callbacks, checks for overlapping or truncated
regions, decodes the snapshot and checks its interrupt limit. A
failed capture leaves the output unchanged. Masked mock interrupt
edges coalesce into a pending bit. The first unmask delivers one
event and clears the bit. Inactive vectors read as masked.

## UAPI and ownership

Zero the request and set `header.version` to `DRM_AIGPU_VERSION` and
`header.size` to the exact struct size. All flags and reserved fields
are zero. Linux and mock commands use the same fixed-width records
with 8-byte alignment for 64-bit fields, no native pointers and no
implicit variable-length tails. Mock and client requests return zero or a negative Linux error
number. Packet codecs return a positive byte count on success. Kernel ioctls use ordinary
Linux syscall error reporting. The mock copies successful responses
back even when the caller's byte buffer is unaligned.

- `QUERY` returns the global inventory, active vectors, capabilities
  and layout revision. It exposes no physical BAR base addresses.
- `LAYOUT` compares the submitted revision and atomically installs
  one to eight disjoint slice specifications. Count zero restores
  one public slice. Unused slots must be zero. An administrator
  can replace the layout only when every slice is empty. A stale
  revision reports `-ESTALE`. A successful transaction increments
  the layout revision. Slot state changes and ordinary allocations
  leave this revision unchanged.
- `SLICE` checks index, revision and owner. GET reports the slot,
  usage and reset count. DRAIN stops new context admission. Existing
  contexts remain usable. Closing the last one stops the slice.
  RESET marks it faulted and transitions its contexts to lost.
  These reservations remain charged until destroyed or closed.
  RESUME requires an empty stopped or faulted slice and rejects
  quarantined units. Only an administrator can mutate state.
- `CONTEXT` creates a file-owned reservation or gets or destroys
  it by handle. The queue mask must be a nonempty subset of the
  slice. Each memory reservation is page aligned and at least one
  is nonzero. Handles increase across all files until exhaustion.
  A second file cannot operate on the first file's handles, even
  with the same UID or administrator privileges.
- `EVENT` reads the first retained record after the caller's cursor.
  Start with zero. Each file has 64 entries and an independent
  sequence. A stale reader receives the oldest available record
  with a count of missed records. A caught-up cursor reports
  `-EAGAIN`. ACK advances the file's poll cursor monotonically.
  It does not erase the history. Layout changes reach all files,
  slice changes reach authorized files, context changes reach their
  owner file and raw interrupt vectors reach administrators.

The kernel driver's read-only `aigpu` PCI attribute group exposes
negotiated link, active vector count, layout revision and slice count.
Reading `accounting` as an administrator reconstructs every live
context reservation and checks the result against the slice totals.
The mock exposes this check as `ag_mock_audit`.

## User-space placement and events

The functions in [control.h](../../sw/driver/aigpu_drm/include/aigpu/control.h)
borrow a transport and never close it. `ag_snapshot_read` returns
the visible subset of a single layout generation. Per-slot occupancy
can change between reads. `ag_place` selects a compatible active
slice by least unused queue capacity, local slack, system slack and
then numeric index. It includes required queue bits and adds free
queues from the lowest index upward. A fixed index requires an
explicit revision.

`ag_acquire` submits the selected reservation to the authoritative
locked handler. It rechecks occupancy after competing allocations
and reconsiders a replacement layout only for an unpinned request.
Snapshot and acquisition loops are each bounded at eight attempts.
Exhaustion returns `-EAGAIN`. `ag_events_read` takes the first response's
latest sequence as its upper bound. Concurrent overwrites inside
that bound count as skipped. Call `ag_events_ack` after processing
the returned batch. Use one acknowledging reader per file.

`ag_mock_poll` uses a monotonic millisecond timeout and wakes on
unplug. A zero timeout is a nonblocking check. Removed devices
reject new traffic with `-ENODEV`. Join active calls before closing
their file. Destroy a device only after all callers have joined and
all files have closed.

## Private memory and software address spaces

[Memory UAPI](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_memory.h)
and [C17 client](../../sw/driver/aigpu_drm/include/aigpu/memory.h)
extend the same endpoint. Check the capability bits returned by QUERY.
A kernel build with 4096-byte pages advertises system objects backed by
private, kernel-mapped GEM shmem and sparse managed objects. No GEM
handles are shared with applications. The module supports no PRIME,
mmap, CPU pointer import, DMA or VRAM allocation. Its private commands
use explicit payloads. The mock has separate zero-initialized host
allocations for the system and modeled local domains. LOCAL requires
`DRM_AIGPU_CAP_LOCAL_MODEL`. Only the mock advertises that bit.

Each ready context owns a software mapping table, objects and accounting
counters. A new table starts at revision 1. MEMORY reports its revision,
limits, usage, transfer byte totals, residency faults and migration
traffic. Read and write totals count completed request bytes. A copy
counts once on each side. Byte counters saturate. Slice reset makes the
context lost. Subsequent memory commands return `-EIO`. Destruction or
file close releases the table, resident pages, saved data and objects even when
mappings, a missed page or a reset are outstanding.

| Resource | Limit |
| --- | ---: |
| Objects per context | 64 |
| Bytes per object | 16 MiB |
| Managed logical bytes per context | 64 MiB |
| Local plus system resident bytes per context | 32 MiB |
| Resident bytes across contexts | 64 MiB |
| Mapped bytes per context, including aliases | 64 MiB |
| Coalesced mapping intervals per context | 128 |
| Live software page-table pages per context / device | 512 / 2048 |
| Operations per BIND transaction | 16 |
| Bytes per copy or fill | 16 MiB |
| Bytes per upload or download ioctl | 1024 |
| Pages per residency ioctl | 256 |
| Pages per TIER or TRIM ioctl | 64 or 32 |
| Distinct managed pages per SERVICE transfer | 32 |
| Saved logical bytes per context / device | 32 / 64 MiB |
| Encoded payload bytes per context / device | 8 / 32 MiB |

These are software admission limits. Metadata, staged mappings, copy
snapshots and temporary migration storage consume additional host
memory. Each resident domain must also fit the reservation. A request
exceeding its domain budget returns `-EDQUOT`. Exhausting a byte or
table budget returns `-ENOSPC`. Exhausting the object slots returns
`-EMFILE`. Allocation errors propagate without changing the domain
or dropping contents.

BO creates a page-aligned local, system or managed object. Handles
increase for the lifetime of the device and are usable only with the
creating file and context. Data versions begin at 1. SEAL permanently
removes write access and requires zero writable mappings. DESTROY
requires zero mappings. The mapped byte count includes aliases, so
it can exceed object length.

### Binding and translation

BIND requires the current mapping revision. Its ordered list of map,
unmap and protect operations publishes a single new revision, or
leaves the original intact. All unused actions must be zero. Each
intermediate interval set must fit the byte and mapping limits.
Addresses occupy the lower canonical Sv48 user range, from 4096
inclusive to 2^47 exclusive. All four address, size, object offset
and object length quantities are page aligned. Permission choices
are read or read/write. Mapping over an existing page fails with
`-EEXIST`. Unmap and protect require full coverage, even across
adjacent objects. A hole fails with `-EFAULT`.

The software walker uses four levels of 512 entries per table with
4 KiB leaves. Directory entries name table pages in the trial tree.
A leaf names the private object slot and page index. These identifiers
have no physical meaning outside the owning context. The address
space has no live IOMMU connection and does not install CPU PTEs.
Each commit replaces the entire tree and starts new access and dirty
bits for the translations. TRANSLATE either enumerates intervals in
address order or returns one byte's mapping, translated offset, data
version, logical domain and current translation bits. Neither query
marks pages.

`ag_vm_read` reads a consistent interval snapshot with bounded retries.
Its other usage fields are a single MEMORY observation. `ag_vm_gap`
searches from either end with a power-of-two alignment and optional
guard bytes. `ag_vm_insert` submits the chosen placement and retries
a stale revision. Guards influence placement only. They do not reserve
unmapped space.

### Transfers and data visibility

TRANSFER addresses either an object and byte offset or a virtual byte
address with object handle zero. A nonzero range version guards object
contents for direct transfers and table revision for virtual ones.
A stale guard returns `-ESTALE`. A single ioctl validates its full
source and destination before changing contents, marks or data versions.
COPY snapshots source bytes before scattering them. If aliases overlap
in the destination, the last write in increasing transfer offset order
wins. FILL repeats a 1, 2, 4, 8 or 16 byte pattern. Its byte count must
be a multiple of the pattern size but the byte offset may be unaligned.
The phase carries across discontiguous pages. Each distinct destination
object advances its data version once per successful write ioctl.

`ag_upload` and `ag_download` check the requested extent before issuing
1024-byte chunks. They carry the appropriate guard to the next chunk.
An error can follow a successful prefix. Inspect `ag_progress.completed`
in bytes and `version` for the next guard. A virtual guard covers
remapping only. Applications must order competing data writes to a
shared virtual range. The client reports `-EPROTO` on inconsistent
responses. A malformed response cannot guarantee whether a device
committed the last operation.

### Managed page handling

Managed objects reserve logical space and start with no resident
pages. A transfer encountering an absent page reports `-EAGAIN` and
posts a file event. FAULT returns a context-local ticket, object,
page offset, requested access and the original virtual address and
revision if applicable. Repeated misses on the same page coalesce
under the original ticket and increment its repeat count. A different
missing page reports `-EBUSY` while this fault is pending. The queue
of file events may wrap independently. Query the fault even if an
event was lost.

Resolve the ticket to system or modeled local memory and retry the
failed transfer. A failed allocation preserves the ticket. Cancel
leaves the page absent. Either operation requires the exact ticket.
A successful prefetch covering the missing page resolves it.
A covering discard, a change to the faulting address space for a
virtual miss, deletion of the object or sealing against the pending
write cancels the ticket. Resolution and cancellation produce separate
events. These software faults do not involve Linux HMM or hardware
page requests.

RESIDENCY can query, clear marks, prefetch or discard a page-aligned
managed range. Prefetch zeroes new pages, restores saved contents,
migrates resident pages while retaining data, marks and versions,
and leaves matching pages in place. The migration counter includes
only moves between resident domains. Discard explicitly drops
contents, clears managed page marks and advances the data version
once per ioctl if any resident or saved pages were dropped.
It requires a writable object. Direct and virtual accesses both update
the managed marks. They are independent of alias-specific translation
bits. CLEAR_MARKS returns previous managed marks and clears only those.
The client splits larger ranges into transactions of at most 256 pages
and reports prefix progress in bytes.

### Fault service example

Compile this example as `client.c` using the host command above.
It commits two pages on demand, migrates them, and verifies the
contents with one virtual mapping.

```c
#include <aigpu/memory.h>
#include <assert.h>
#include <errno.h>

int main(void) {
  struct drm_aigpu_resources caps = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct ag_pci_image image;
  struct ag_mock_device *device;
  struct ag_mock_file *file;
  struct ag_endpoint endpoint;
  struct ag_placement request = {
    .local_bytes = 8192, .system_bytes = 8192, .queue_count = 1, .slice = AG_ANY_SLICE,
  };
  struct drm_aigpu_context context;
  struct drm_aigpu_bo object;
  struct ag_gap gap = {4096, 1ULL << 30, 8192, 4096, 4096, 4096, 0};
  struct drm_aigpu_range target = {0};
  struct drm_aigpu_range storage = {0};
  struct ag_progress progress;
  struct drm_aigpu_fault fault;
  __u64 ctx;
  unsigned int code = 0x12345678;
  unsigned int result[2048];
  int rc;

  assert(!ag_mock_image(&caps, &image));
  assert(!ag_mock_probe(&image, 4, &device));
  assert(!ag_mock_open(device, 100, 0, &file));
  assert(!ag_mock_endpoint(file, &endpoint));
  assert(!ag_acquire(&endpoint, &request, &context));
  ctx = context.handle;
  assert(!ag_buffer_new(&endpoint, ctx, DRM_AIGPU_DOMAIN_MANAGED, 8192, &object));
  assert(!ag_vm_insert(&endpoint, ctx, object.handle, 0,
                       DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE,
                       &gap, &target.offset, &target.version));
  do {
    rc = ag_fill(&endpoint, ctx, target, &code, sizeof(code), 8192, 0);
    if (rc == -EAGAIN) {
      assert(!ag_pending_fault(&endpoint, ctx, &fault));
      assert(!ag_resolve(&endpoint, &fault, DRM_AIGPU_DOMAIN_SYSTEM));
    }
  } while (rc == -EAGAIN);
  assert(!rc);
  storage.object = object.handle;
  assert(!ag_prefetch(&endpoint, ctx, storage, 8192, DRM_AIGPU_DOMAIN_LOCAL, &progress));
  assert(!ag_download(&endpoint, ctx, target, result, sizeof(result), &progress));
  for (unsigned int i = 0; i < 2048; ++i) {
    assert(result[i] == code);
  }
  assert(!ag_release(&endpoint, ctx));
  assert(!ag_mock_close(file));
  assert(!ag_mock_destroy(device));
}
```

## Software command queues

The [queue UAPI](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_queue.h)
requires `DRM_AIGPU_CAP_SOFTWARE_QUEUES`. The mock and 4096-byte-page
module share the queue handlers. A submitted line names only context
virtual addresses. The kernel path requires explicit STEP calls. The
mock also provides an optional asynchronous executor. Both run CPU
operations under the same device mutex as memory management.
No operation writes a hardware doorbell, configures an engine, triggers
a kernel launch, or measures CP timing. The command-processor design
and the existing Vortex runtime are unchanged.

### Wire format

[packet.h](../../sw/driver/aigpu_drm/include/aigpu/packet.h) encodes a
strict subset of the [CP command format](command_processor.md#2-command-abi-and-isa).
Each 64-byte line contains one or more complete, four-byte-aligned
commands. The four header bytes are opcode, zero, zero, zero. All
arguments are little-endian, with no padding between the header and
arguments. Unused bytes at the end of each line must be zero. A
nonzero flag, unknown opcode, partial command, empty line or nonzero
padding rejects the entire submission. A zero remainder terminates
the line.

| Opcode | Bytes | Arguments in wire order |
| --- | ---: | --- |
| 0x03 MEM_COPY | 28 | u64 destination, u64 source, u64 length in bytes |
| 0x07 FENCE | 8 | u32 scope mask, DMA bit 0 and GPU bit 1, at least one required |
| 0x08 EVENT_SIGNAL | 20 | u64 address, u64 value |
| 0x09 EVENT_WAIT | 28 | u64 address, u64 target, u64 unsigned compare, EQ 0, GE 1, GT 2, NE 3 |

A COPY snapshots 1 through 262144 source bytes before committing
writes. SIGNAL stores a little-endian 64-bit value. WAIT reads and
tests one value. Both require eight-byte alignment. Each queue
executes commands strictly in order. A FENCE at the head implies all
earlier operations on the same queue have completed. Both scope bits
have this same software ordering guarantee. Use explicit counters
for ordering across lanes.

### Submission and lifecycle

A QUEUE binds one bit of a context's reservation mask by index 0
through 63. One live queue may occupy each lane. Capacity is a power
of two between 4 and 256 commands. A new queue starts open, with
all three progress counters at zero. Its handle increases across files
and is valid only in its creating file and context.

- SUBMIT compares the old submitted count and the VM revision,
  validates 1 through 16 lines including access permissions on every
  referenced page, and reserves enough free slots. `-ESTALE` reports
  a lost comparison, `-ENOSPC` insufficient credits. Unused lines
  must be zero. A failure preserves the ring and all progress counters.
  On success the returned sequence interval is inclusive, starts at
  the old count plus one, and associates the opaque cookie with every
  command. `submitted` advances to the last sequence.
- DOORBELL advances `posted` after comparing its old value. A producer
  may expose any nonempty prefix of the staged commands. SUBMIT with
  `publish = 1` also posts its whole batch, provided no older commands
  are staged. The two changes are atomic. An unposted command cannot
  execute, even on a shared context with an active background executor.
- Successful retirement advances `completed`. Free capacity equals
  `capacity - (submitted - completed)`. Slot reuse never reuses a
  sequence. INSPECT reads a retained command, cookie, VM revision,
  state, issue attempts and last WAIT observation. An overwritten
  sequence returns `-ESTALE`. Tickets within the successful prefix
  still report success through `ag_ticket_status` after slot reuse.
- DRAIN seals a queue against further submission and closes it after
  the last posted command retires. It rejects staged work with
  `-EBUSY`. ABORT cancels every outstanding sequence on a running
  queue. It preserves existing terminal results. DESTROY requires a
  closed, failed or aborted queue and invalidates all its tickets.
  Closing a context frees its rings even when commands remain.
- A failed command stops its queue permanently, preserves the successful
  prefix and cancels all following commands, including staged ones.
  The first failed ticket reports its own error and later ones report
  `-ECANCELED`. A VM revision change between submission and issue fails
  the command with `-ESTALE`, even for a fence. Slice reset causes
  subsequent operations on the lost context to return `-EIO`.

### Progress, faults and events

STEP attempts up to 64 commands in a single context. A persistent
round-robin cursor advances on each attempt and a context-wide serial
numbers attempts from one. A successful copy or signal permits another
probe of a prior unsatisfied WAIT within that STEP. A page miss blocks
its lane until a later STEP. Multiple lanes can share the first
pending context fault. A lane encountering another missing page waits
on the same outstanding ticket before it can report its own fault.
Service managed faults as described above. Canceling a fault leaves
the command pending and a future attempt can raise a new ticket.

STEP reports attempted commands, successful retirements, bytes
transferred and a mask of lanes serviced during the call. Its other
masks describe the end of the sweep. Ready, waiting and faulted
identify running queues with a posted head by the outcome of its last
attempt. A blocked head is rechecked on a later sweep even after a
host write or fault resolution. Staged lanes can also have a posted
head. Failed identifies terminal failures only. Aborted and closed
queues are absent from the masks.

Queue byte totals count completed transfers and successful reads
including false WAIT comparisons. The wait counter counts only
false comparisons, and misses counts attempts deferred by a pending
page fault. Memory totals include this traffic. New blocked reasons
or tickets, idle transitions at the posted tail, closure, abort and
failure generate owner-file events with the queue handle in `value`.
A drain closing at the tail posts closure instead of idle. A repeated
miss on the same ticket or a repeated false comparison produces no
additional blocked event. Inspect queue state after event loss.

### C client and asynchronous execution

Start a zeroed `ag_batch` using
[queue.h](../../sw/driver/aigpu_drm/include/aigpu/queue.h).
Builders commit the entire expansion or leave the batch unchanged.
`ag_batch_measure` reports command bytes, padded bytes and minimum
traffic for one successful pass with one probe per WAIT. A long
`ag_batch_move` uses forward or reverse chunks to preserve overlapping
moves. `ag_batch_fill64` doubles a seeded prefix and requires aligned
whole words. `ag_batch_blit` checks the extent and nonoverlap of the
bounding spans of two pitched volumes and coalesces contiguous rows
and planes. Strides are in bytes. For operations spanning commands,
keep the buffers exclusive and avoid unexpected virtual aliases.
A caller must account for partial completion if a later command fails.

`ag_drive` checks one ticket and steps the entire context up to the
requested number of full sweeps. It returns `-EINPROGRESS` if a sweep
makes no progress and `-ETIMEDOUT` when the budget runs out. Its
optional final STEP output changes only after a successful STEP.
`ag_mock_wait` instead waits on the device's monotonic condition
variable. Timeout zero only checks the ticket. Waiting never issues a
command.

`ag_mock_executor_start` starts one background worker for a context.
It runs full sweeps until no commands retire, then sleeps on the
device change notification. Wakeups can include unrelated work or
spurious notifications. No event acknowledgement is required for the
worker to run. Read `ag_mock_executor_stats` for progress and exit
status. A command failure affects its queue only. Context release,
slice reset, unplug or a STEP error exits the worker. Even after exit,
the file remains pinned until `ag_mock_executor_stop` joins the
thread. Stop leaves pending commands intact. It consumes the executor
on success and requires exclusive access to that executor handle.
Stop executors and join pending callers before closing the file.

### Cross-lane example

Compile as `client.c` with the host command above. The consumer waits
for a producer on a separate lane and copies the published value.

```c
#include <aigpu/queue.h>
#include <assert.h>

int main(void) {
  struct drm_aigpu_resources caps = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct ag_pci_image image;
  struct ag_mock_device *device;
  struct ag_mock_file *file;
  struct ag_endpoint api;
  struct ag_placement placement = {
    .system_bytes = 4096, .minimum_queues = 3, .queue_count = 2, .slice = AG_ANY_SLICE,
  };
  struct drm_aigpu_context context;
  struct drm_aigpu_bo object;
  struct drm_aigpu_queue producer, consumer;
  struct ag_gap gap = {4096, 1ULL << 32, 4096, 4096, 0, 0, 0};
  struct drm_aigpu_range counter = {0};
  struct ag_mock_executor *worker;
  struct ag_batch notify = {0}, copy = {0};
  struct ag_submission job = { .publish = 1 };
  struct ag_ticket first, last;
  struct ag_progress progress;
  __u8 result[8];

  assert(!ag_mock_image(&caps, &image));
  assert(!ag_mock_probe(&image, 4, &device));
  assert(!ag_mock_open(device, 100, 0, &file));
  assert(!ag_mock_endpoint(file, &api));
  assert(!ag_acquire(&api, &placement, &context));
  job.context = context.handle;
  assert(!ag_buffer_new(&api, job.context, DRM_AIGPU_DOMAIN_SYSTEM, 4096, &object));
  assert(!ag_vm_insert(&api, job.context, object.handle, 0,
                       DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE,
                       &gap, &counter.offset, &job.revision));
  assert(!ag_queue_new(&api, job.context, 0, 8, &consumer));
  assert(!ag_queue_new(&api, job.context, 1, 8, &producer));
  assert(!ag_batch_wait(&copy, counter.offset, 123, DRM_AIGPU_COMPARE_EQ));
  assert(!ag_batch_move(&copy, counter.offset + 8, counter.offset, 8));
  assert(!ag_batch_signal(&notify, counter.offset, 123));
  assert(!ag_mock_executor_start(file, job.context, &worker));
  job.queue = consumer.queue;
  assert(!ag_submit_batch(&api, &job, &copy, &last));
  job.queue = producer.queue;
  assert(!ag_submit_batch(&api, &job, &notify, &first));
  assert(!ag_mock_wait(file, &last, 5000));
  assert(!ag_mock_wait(file, &first, 0));
  assert(!ag_mock_executor_stop(worker, NULL));
  counter.offset += 8;
  assert(!ag_download(&api, job.context, counter, result, 8, &progress));
  assert(result[0] == 123 && result[7] == 0);
  assert(!ag_release(&api, job.context));
  assert(!ag_mock_close(file));
  assert(!ag_mock_destroy(device));
}
```

## Optional RAS and environmental telemetry

[Health UAPI](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_health.h)
extends the same device, context and event state. Check
`DRM_AIGPU_CAP_HEALTH` before using it. HEALTH, HEALTH_LOG and RECOVER
require an administrator. These commands take 312, 200 and 64 bytes
respectively. A device without a source rejects them with
`-EOPNOTSUPP` for an administrator.

### Capture and units

The proposed register block in
[sensor.h](../../sw/driver/aigpu_drm/include/aigpu/sensor.h) starts at
BAR0 byte offset 0x100. It is separate from the 64-byte identity.
The table uses dword indices relative to that offset. The producer
publishes little-endian words, with the low word of a pair first.

| Dword | Contents |
| --- | --- |
| 0–1 | Magic 0x31484741 and version 1 |
| 2–3 | Sensor and feature bitmaps |
| 4–6 | Signed warm and critical temperatures and positive hysteresis delta in m°C |
| 7–8 | Power threshold and positive hysteresis delta in µW |
| 9–13 | Reserved zero |
| 14–15 | Publication stamp and unused word |
| 16–19 | Source sequence and measurement time in ns, both 64-bit |
| 20 | Valid measurement bitmap |
| 21–24 | Signed die 0, die 1, HBM 0 and HBM 1 temperatures in m°C |
| 25–28 | Board power in µW, fan RPM, core mV and core kHz |
| 29–33 | ECC kind, unit type, physical unit index, count and syndrome |
| 34–35 | 64-bit diagnostic row identifier |

The descriptor is static. Missing magic disables the extension.
Invalid fields with matching magic fail setup. Bit positions zero
through seven correspond to the eight measurements in table order.
Bit zero in the independent features word advertises ECC. At least
one sensor or ECC must be present. Thresholds are zero for an absent
class. Warm starts at 10,000 m°C or higher. Critical must exceed
warm and be at most 150,000 m°C. Thermal hysteresis cannot exceed
warm or the difference between critical and warm. A power threshold
ranges from 1 to 2,000,000,000 µW and its hysteresis cannot exceed
the threshold.

An unset valid bit requires a zero field. A set bit must refer to
an advertised sensor. Temperatures range from −40,000 to 150,000
m°C. Power, fan speed, voltage and clock range from zero to
2,000,000,000 µW, 200,000 RPM, 5,000 mV and 10,000,000 kHz respectively.
These bounds check the encoding. They give no calibration or accuracy
guarantee. An ECC report contains one positive delta for a corrected,
uncorrectable, scrubbed or poisoned record. The unit names one
available cluster, cache bank or memory channel by its physical bit
index. Row identifiers are opaque to the host. An absent ECC record
has six zero fields including the row.

The producer sets the stamp odd before changing a frame and publishes
a new nonzero even stamp after completing all fields. The reader
assumes stamp values cannot wrap during one capture. It accepts one
frame only between matching nonzero even stamp reads. A zero opening
stamp returns `-ENODATA`. A busy writer or changed stamp returns
`-EAGAIN` with no retry loop. Source sequence starts at one.
Each new report requires a strictly later sequence and timestamp.
First timestamp zero is legal. Repeated reads of the current
identical frame are harmless while the source is healthy.

The Linux path attempts a capture before installing interrupt
handlers, then on each successful threaded interrupt for this device.
It performs no periodic polling. The synthetic VFIO snapshot retains
its original identity-only contract. Tests can install a descriptor
once with `ag_mock_health_enable` while no files are open and drive
the optional source separately in either of two ways.

- `ag_mock_health_publish` validates a normalized input before
  changing state. Malformed test input leaves the device unchanged.
- `ag_mock_health_capture` reads the proposed frame via a caller's
  dword callback, outside the device lock. Serialize calls from a
  single producer. A malformed published frame is a source failure.
  A busy writer preserves the last reading. The absence of a frame
  before the first reading is expected. After the first reading,
  a zero opening stamp is a source failure.

### Journal, quarantine and recovery

HEALTH returns static limits, the latest accepted observation,
current quarantine, generation, active layout revision and lifetime
counters. Before the first sample the last ticket is zero, with an
initial source status of `-ENODATA`. Generation starts at one. It
advances on each accepted report, source failure and recovery.
Counters for ECC deltas and source errors saturate at the maximum
unsigned 64-bit value. A generation at that limit prevents further
acceptance and recovery.

HEALTH_LOG reads one immutable observation after a cursor. Start at
zero. The latest 32 observations remain available by ticket, separate
from each file's event journal. A caught-up reader gets `-EAGAIN`.
A future cursor gets `-EINVAL`. Check `skipped` for overwritten
observations and `gap` for missing source sequences just before that
observation. Cumulative source loss equals the last accepted source
sequence minus its ticket. Observations record the layout and mask of
all affected slices at capture time. Later layout changes, errors or
acknowledgements leave these historical fields intact.

The shared software handler applies these policies under the device
lock.

- Each thermometer has independent warm and critical alarms. Alarm
  state rises at or above the threshold and clears at or below
  threshold minus hysteresis. A missing input holds the previous
  alarm state. Power uses the same rule with a warning only.
- A critical temperature, missing source sequences or a source failure
  each latch a separate device-wide reason. Uncorrectable and poison
  records latch only their reported physical units. Every intersecting
  slice faults and its contexts become lost. Resources remain charged
  until release, as on reset. A replacement layout cannot include a
  quarantined unit. This includes restoration of the public slice.
  Spare units can support an unaffected layout after context release.
- Newly faulted slices post QUARANTINE to authorized viewers and
  affected owners also receive LOST records. HEALTH events report
  initial data, alarm transitions, ECC records, gaps, the first
  source failure per latch and a return to valid readings. HEALTH
  and RECOVERY events reach administrator files. Their `value`
  carries the generation. Sample the journal separately for steady
  readings.
- RECOVER acknowledges a nonempty subset of active latches. Supply
  both current layout revision and generation, or get `-ESTALE`.
  There must be a current valid source, no gap on the latest report,
  no matching latest uncorrectable or poison record, and no context
  on any slice covered by the acknowledgement. Clearing a global
  latch also requires valid readings from all advertised thermometers
  with all warm alarms clear. A successful acknowledgement increments
  the recovery count. Explicitly RESUME each empty faulted slice
  after all applicable reasons have cleared.

This handler consumes source reports and implements software admission
and containment. The implementation performs no physical ECC repair,
sensor calibration, fan control, clock change or electrical protection.
An acknowledgement represents an external operator judgement.

### Linux readers and userspace monitoring

The Linux module exposes the read-only PCI group `aigpu_ras` with
mode 0400 and a CAP_SYS_ADMIN check. It includes source status,
generation, samples, missing sequences, read errors, timestamp,
ECC totals, quarantine masks, recoveries and core clock. ECC totals
return `-ENODATA` when unsupported or before a sample. With reachable
Linux hwmon support, supported temperature, voltage, fan and power
channels receive read-only 0444 attributes. Temperatures expose max
and critical levels with absolute clear temperatures and alarms.
Power exposes max and its alarm. Measurements are cached. Input and
alarm reads report source errors or `-ENODATA` for missing readings.
Check the source timestamp independently for freshness. Kernel
coverage is the offline module build only.

[health.h](../../sw/driver/aigpu_drm/include/aigpu/health.h) supplies a
bounded userspace monitor. Initialize it with one device's descriptor.
`ag_monitor_pull` processes at most 32 records per call and reports
the completed prefix even on a subsequent error. An application can
instead submit each successful HEALTH_LOG reply to `ag_monitor_accept`.
A rejected record leaves the monitor unchanged.

The summary records minima, maxima and counts per input from valid
samples only. ECC totals cover the records consumed. Covered intervals
require consecutive, gap-free reports with both bounding readings
valid on that sensor. A nonzero maximum interval rejects longer
spans from integration. Alarm durations use the earlier state.
Power integration estimates energy by the trapezoidal rule and
preserves the fractional µJ numerator over 2,000,000,000. Overflow
saturates energy and makes `ag_monitor_average_power` return
`-EOVERFLOW`. Otherwise that function returns the covered mean in
whole µW rounded down, or `-ENODATA` without a covered interval.

This standalone host client supplies two measurements 100 ms apart
and verifies the resulting mean power and energy estimate.

```c
#include <aigpu/health.h>
#include <assert.h>

int main(void) {
  struct drm_aigpu_resources caps = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct drm_aigpu_limits limits = {
    .sensors = DRM_AIGPU_SENSOR_POWER,
    .power_limit_uw = 300000000,
    .power_hysteresis_uw = 5000000,
  };
  struct drm_aigpu_sample frame = {
    .sequence = 1, .valid = DRM_AIGPU_SENSOR_POWER, .power_uw = 200000000,
  };
  struct ag_pci_image image;
  struct ag_mock_device *device;
  struct ag_mock_file *admin;
  struct ag_endpoint api;
  struct drm_aigpu_health health;
  struct ag_monitor monitor;
  __u32 completed, average;

  assert(!ag_mock_image(&caps, &image));
  assert(!ag_mock_probe(&image, 4, &device));
  assert(!ag_mock_health_enable(device, &limits));
  assert(!ag_mock_open(device, 0, 1, &admin));
  assert(!ag_mock_endpoint(admin, &api));
  assert(!ag_mock_health_publish(device, &frame));
  ++frame.sequence;
  frame.timestamp_ns = 100000000;
  frame.power_uw = 250000000;
  assert(!ag_mock_health_publish(device, &frame));
  assert(!ag_health_read(&api, &health));
  assert(!ag_monitor_start(&monitor, &health.limits, 100000000));
  assert(!ag_monitor_pull(&monitor, &api, 8, &completed));
  assert(completed == 2 && monitor.summary.energy_uj == 22500000);
  assert(!ag_monitor_average_power(&monitor, &average) && average == 225000000);
  assert(!ag_mock_close(admin));
  assert(!ag_mock_destroy(device));
}
```

## Software evidence for a reserved context

The optional [attestation library](../../sw/driver/aigpu_drm/include/aigpu/attest.h)
exercises the W26 challenge and reporting path entirely in a host test
process. Use it to test application policy, report transport, context
ownership and the contents of sealed buffers. There is no device
identity certificate, hardware key store, measured boot, encrypted
memory or confidential execution. The host controls both mock state
and test credentials. The measurement of a supplied manifest says
nothing about the actual firmware installed on any machine.

The offline Linux driver recognizes the two new
[ioctl layouts](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_attest.h).
It has no provider and returns `-EOPNOTSUPP` on a well-formed request.
Ordinary mock devices also start without this capability. Only an
explicit call to `ag_mock_attest_enable` before the first successful
file open installs the test provider. Enrollment is single-use for a
device lifetime. Closing all files does not reopen enrollment.

Enrollment uses OpenSSL 3 EVP to generate an ephemeral Ed25519 key,
a random instance identifier and a SHA-256 digest of the exact supplied
manifest bytes. The test application assigns a nonzero security version.
The key remains inside the provider and is released on final mock
device destruction. No key file or external service is used. Preserve
the **public identity returned at enrollment** in verifier state
independently of the report channel. Discovery with ATTEST_INFO
returns an unauthenticated identity copy and an issuance counter. It
cannot establish trust.

### Evidence contract

Set the capability check to require both `DRM_AIGPU_CAP_MOCK` and
`DRM_AIGPU_CAP_MOCK_ATTEST`. A verifier supplies a fresh 32-byte
nonce, a context handle, its current layout revision, an opaque 64-byte
application binding and up to four subjects in increasing application
role order. Zero trailing entries and reserved fields. Each subject
names a distinct object handle, a nonzero exact data version and a
nonzero role. A zero count requests context evidence only.

ATTEST takes one snapshot under the device mutex. The requesting file
must own a ready context in an active slice. A foreign context or
object returns `-ENOENT`, a stale revision or version returns
`-ESTALE`, a draining slice returns `-EBUSY`, and a lost context
returns `-EIO`. Evidence includes the opening UID and administrator
flag, slice owner, current context count, reset count for this layout,
capabilities, physical resource masks, quotas and the actual reservation.
These are observations at issuance time. Later release, reset or
resource reconfiguration cannot invalidate a signature retroactively.

Each object must be sealed read-only and belong to that same context.
A mutable object returns `-EACCES`. Every managed page must be
resident or collection returns `-ENODATA`. Measurement visits every
allocation byte once in object offset order, including page padding.
It preserves access marks, placement and transfer counters. A migration
can retain the signed domain, version and digest since MANAGED denotes
the allocation class. Use `ag_attest_measure` to hash known contents
with optional zero padding to the next 4096-byte boundary. Supply
the expected complete bytes when the allocation has other padding.

The signature covers all 608 payload bytes. All integer fields inside
this payload use little endian. The outer ioctl and decoded
[claims](../../sw/driver/aigpu_drm/include/aigpu/claims.h) use native
byte order. Offsets below are decimal bytes from the payload start.

| Offset | Length | Field |
| ---: | ---: | --- |
| 0 | 16 | Eight ASCII bytes `AIGPUSW1`, u32 format 1, u32 size 608 |
| 16 | 96 | Four u32 identity fields, 16-byte instance, 32-byte public key and 32-byte manifest digest |
| 112 | 24 | u64 issuance sequence, context and layout revision |
| 136 | 24 | u32 slice, file UID, owner UID, administrator, contexts and subject count |
| 160 | 16 | u64 slice resets and device capabilities |
| 176 | 48 | Six u64 slice resources in UAPI order |
| 224 | 24 | Three u64 context reservation fields in UAPI order |
| 248 | 32 | Verifier nonce |
| 280 | 64 | Application report data |
| 344 | 256 | Four slots of 64 bytes each, zero when absent |
| 600 | 8 | Reserved zero |

A subject slot contains three u64 fields for handle, version and byte
count, two u32 fields for allocation domain and application role, and
a 32-byte SHA-256 digest. The 64-byte Ed25519 signature follows the
payload. The sequence starts at one and never wraps. A failure before
signing leaves it unchanged. Transport errors after the provider issues
a report may consume a sequence number.

### Verification and ticket accounting

`ag_attest_collect` checks response structure and request binding.
It cannot authenticate the response. `ag_attest_verify` checks the
signature with the pre-enrolled key, requires the full expected
identity, binds the challenge and applies verifier policy. Invalid
signatures or identities fail, binding mismatches return `-ESTALE`,
and unsatisfied policy returns `-EACCES`. The output claims are
published only on success. Always check the return code before using
the output. Stateless callers must arrange their own fresh random
nonces, expiry and one-time acceptance.

The policy matches UID, context, revision, slice and application bytes
exactly. It accepts a superset of the requested queue mask and at least
the requested page-aligned memory reservation. Object roles, handles,
versions, lengths, domains and digests must match exactly. Additional
flags require a private slice owned by that UID, a single live context,
a non-administrator file or zero resets since layout installation.

For local experiments, use the thread-safe verifier ledger. It copies
the trusted identity and each issued policy, draws a random nonce per
challenge, and tracks up to 256 outstanding tickets with a lifetime of
one nanosecond to 300 seconds on CLOCK_MONOTONIC. Numbers are local
to a ledger. Successful completion consumes the ticket exactly once.
The deadline is checked before and after verification. An invalid report
leaves the ticket pending unless it expired. Cancel unused tickets.
Any operation inspecting the ledger may reap expired tickets. A finish
or cancel observing its own expiry returns `-ETIMEDOUT`. Missing,
consumed and previously reaped tickets return `-ENOENT`.

A snapshot counts accepted, canceled, expired and pending tickets,
which together equal issued tickets. Rejected validation attempts are
counted separately and saturate. The highest accepted provider sequence
is diagnostic. Reports can arrive out of order. Destroy the ledger
only after all callers have returned. It has no persistent state or
cross-process replay database.

### Optional build and example

Install the OpenSSL 3 development headers and pkg-config in the host
build environment. From the configured build tree, run the separate
target below. The base driver and module retain their existing
dependencies.

```sh
make -j1 -C tests/driver/aigpu_drm/attest check
make -j1 -C tests/driver/aigpu_drm/attest check SANITIZE=address,undefined
make -j1 -C tests/driver/aigpu_drm/attest check SANITIZE=thread
cc -std=c17 -I"$SRC/sw/driver/aigpu_drm/include" report.c \
  sw/driver/aigpu_drm/attest/obj/release/libaigpu_attest.a \
  sw/driver/aigpu_drm/obj/release/libaigpu_drm_mock.a \
  $(pkg-config --libs libcrypto) -pthread -o report
./report
```

This `report.c` checks one sealed page in a public slice with a
single non-administrator context. All identity and challenge state is
transient. Compile this assertion-based example with assertions enabled.

```c
#include <aigpu/attest.h>
#include <aigpu/memory.h>
#include <assert.h>
#include <errno.h>

int main(void) {
  struct drm_aigpu_resources caps = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct ag_pci_image image;
  struct ag_mock_device *device;
  struct ag_mock_file *file;
  struct ag_endpoint endpoint;
  struct ag_placement placement = {
    .system_bytes = 4096, .queue_count = 1, .slice = AG_ANY_SLICE,
  };
  struct drm_aigpu_context context;
  struct drm_aigpu_identity pinned;
  struct ag_verifier_options options = {.lifetime_ns = 10000000000ULL, .capacity = 4};
  struct ag_verifier *verifier;
  struct drm_aigpu_bo object;
  struct ag_progress progress;
  struct ag_expectation policy = {
    .uid = 100, .requirements = AG_ATTEST_NONADMIN | AG_ATTEST_SOLE_CONTEXT,
    .count = 1, .report_data = {1, 7},
  };
  struct ag_measurement *weight = &policy.objects[0];
  const unsigned char bytes[] = {3, 2, 5, 1};
  struct ag_pending pending;
  struct drm_aigpu_evidence evidence;
  struct ag_claims claims;

  assert(!ag_mock_image(&caps, &image));
  assert(!ag_mock_probe(&image, 4, &device));
  assert(!ag_mock_attest_enable(device, 7, "fixture", 7, &pinned));
  assert(!ag_verifier_new(&pinned, options, &verifier));
  assert(!ag_mock_open(device, 100, 0, &file));
  assert(!ag_mock_endpoint(file, &endpoint));
  assert(!ag_acquire(&endpoint, &placement, &context));
  policy.context = context.handle;
  policy.revision = context.revision;
  policy.slice = context.slice;
  policy.minimum = context.reservation;
  assert(!ag_buffer_new(&endpoint, context.handle, DRM_AIGPU_DOMAIN_SYSTEM, 4096, &object));
  struct drm_aigpu_range target = {object.handle, 0, object.version};
  assert(!ag_upload(&endpoint, context.handle, target, bytes, sizeof(bytes), &progress));
  assert(!ag_buffer_seal(&endpoint, context.handle, object.handle));
  weight->role = 1;
  weight->handle = object.handle;
  weight->version = progress.version;
  weight->domain = object.domain;
  weight->bytes = object.bytes;
  assert(!ag_attest_measure(bytes, sizeof(bytes), object.bytes, weight->digest));
  assert(!ag_verifier_issue(verifier, &policy, &pending));
  assert(!ag_attest_collect(&endpoint, &pending.challenge, &evidence));
  assert(!ag_verifier_finish(verifier, pending.ticket, &evidence, &claims));
  assert(claims.sequence == 1 && claims.count == 1);
  assert(ag_verifier_finish(verifier, pending.ticket, &evidence, &claims) == -ENOENT);
  ag_verifier_destroy(verifier);
  assert(!ag_release(&endpoint, context.handle));
  assert(!ag_mock_close(file));
  assert(!ag_mock_destroy(device));
}
```

## Evicting managed pages with lossless backing

The optional [managed tier](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_tier.h)
extends a context's private storage. Check `DRM_AIGPU_CAP_TIER`.
An evicted page loses its resident domain and keeps its data version.
Like any absent page, it raises a software fault on access. The existing
RESOLVE and PREFETCH commands restore saved contents under the same
domain reservation checks. Queue replay, aliases and direct object
operations all observe the same state. An evicted object cannot be
measured by ATTEST until all its pages are resident again.

The software model holds its encoded backing in host memory. No disk
I/O, OS reclaim hooks, device-side compression, hardware fault handling
or automatic eviction on allocation failure is involved. A page stays
resident until an explicit migration, discard, eviction, trim or
destruction. RETAIN prevents eviction and trim. Explicit discard of
a writable page always remains possible. Sealed objects may be evicted
and restored. A read-only page cannot be discarded.

### Placement and accounting

TIER accepts an aligned object range, a page count of 1 through 64 and
an optional data version guard. GET returns page records. ADVISE sets
a priority from zero through seven, an optional preferred residence
domain, and a RETAIN flag on every selected page, including holes.
Zeroes clear all advice. The preferred domain records the client's
placement preference. PREFETCH and RESOLVE always use the domain named
by their caller. A kernel without the local model rejects a preference
for LOCAL. Advice survives discard. EVICT saves only resident pages
and fails with `-EBUSY` if any of them carry RETAIN. Existing saved
pages and holes need no additional backing.

All three operations return the resulting page records. The `evicted`
bit mask identifies newly saved pages, and byte totals describe only
those pages. A page is in exactly one state.

| State | Domain | Saved | Marks | Encoded bytes |
| --- | --- | --- | --- | ---: |
| Hole | zero | 0 | zero | 0 |
| Resident | SYSTEM or LOCAL | 0 | current | 0 |
| Saved | zero | 1 | zero | 0 through 4096 |

A successful TRANSFER touching managed memory advances the context's
stamp once. All managed pages read or written by that transfer receive
that stamp. A client upload or download can require several transfers.
Failed transfers, ordinary buffer operations touching no managed pages,
query, prefetch and eviction leave the clock unchanged. The stamp
survives clearing marks, migration and eviction. Discard clears it.
Restored pages start with cleared managed marks. Eviction leaves the
independent alias translation bits unchanged.

The private codec considers each 64-byte line. It omits all-zero lines,
records a repeated four-byte word once, and otherwise copies the
literal bytes. Two 64-bit masks identify the representations. Payloads
preserve all bit patterns, including floating-point NaNs and signed
zeros. A zero page still has a backing record. The saved logical budget
bounds that metadata even with no encoded payloads.

CACHE reports managed resident bytes by domain and the number protected
by RETAIN. Current saved and encoded totals are separate from resident
usage. It returns per-context backing limits. Device-wide budgets can
cause earlier failure. On a new eviction the implementation stages
every selected page before releasing any resident backing. Allocation
failure, `-ENOSPC` or a stale version leaves the entire ioctl
uncommitted. The same principle applies to restore. Failed fault
resolution preserves the original ticket and saved contents.

Cumulative counters saturate at the largest unsigned 64-bit value.
Until saturation, evicted logical bytes minus restored bytes minus
discarded saved bytes equals current saved logical bytes. Deleting
a buffer counts its remaining saved pages as discarded. The cumulative
encoded counter includes only committed backing payloads. Allocator
overhead, metadata and transient workspace are outside the byte limits.

### Pressure policy

TRIM inspects this context's managed resident pages. Filter by maximum
priority, optional domain, optional inclusive stamp cutoff and optionally
require a clear dirty bit. Stamp cutoff zero disables that filter.
RETAIN always excludes a page. The ordering is increasing priority,
oldest stamp, clean before dirty, then lower object handle and offset.
An untouched page has stamp zero. A saturated clock can leave ties.

Set `limit` between 1 and 32 and `minimum` from zero through that limit.
The result reports the total eligible pages and the ordered prefix
up to the limit. Each record includes the pre-eviction placement,
version, marks and encoded payload cost. Fewer than `minimum` eligible
pages, or insufficient backing space for that entire prefix, returns
`-ENOSPC`. There is no unreported substitution of a cheaper victim.
DRY_RUN stages the same payloads and checks the same limits, then frees
them without changing state or counters. It reserves nothing for a
later commit.

The [C17 client](../../sw/driver/aigpu_drm/include/aigpu/tier.h)
checks reply structure, guards, ordering and reported arithmetic.
A malformed reply returns `-EPROTO`. A transport failure or a damaged
receipt can leave the actual operation committed. Read back the state
before retrying. Large object ranges use batches with one data version
guard. `ag_tier_progress` includes the confirmed prefix in bytes and the
number of newly evicted and encoded bytes. It cannot guarantee a
consistent placement snapshot across calls. Another client sharing
the context may change placement without changing the data version.

### Protected working set example

This client retains a small working set, frees the remaining resident
budget and checks the restored contents.

```c
#include <aigpu/tier.h>
#include <assert.h>

int main(void) {
  struct drm_aigpu_resources caps = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct ag_pci_image image;
  struct ag_mock_device *device;
  struct ag_mock_file *file;
  struct ag_endpoint endpoint;
  struct ag_placement request = {
    .system_bytes = 12288, .queue_count = 1, .slice = AG_ANY_SLICE,
  };
  struct drm_aigpu_context context;
  struct drm_aigpu_bo object;
  struct drm_aigpu_range all = {0};
  struct drm_aigpu_advice keep = { .flags = DRM_AIGPU_RETAIN };
  struct drm_aigpu_pressure policy = { .limit = 2, .minimum = 2 };
  struct drm_aigpu_trim trimmed;
  struct drm_aigpu_cache cache;
  struct ag_tier_progress result;
  struct ag_progress io;
  __u32 word = 0x1a2b3c4d, actual = 0;
  __u64 ctx;

  assert(!ag_mock_image(&caps, &image));
  assert(!ag_mock_probe(&image, 4, &device));
  assert(!ag_mock_open(device, 100, 0, &file));
  assert(!ag_mock_endpoint(file, &endpoint));
  assert(!ag_acquire(&endpoint, &request, &context));
  ctx = context.handle;
  assert(!ag_buffer_new(&endpoint, ctx, DRM_AIGPU_DOMAIN_MANAGED, 12288, &object));
  all.object = object.handle;
  assert(!ag_prefetch(&endpoint, ctx, all, 12288, DRM_AIGPU_DOMAIN_SYSTEM, &io));
  assert(!ag_fill(&endpoint, ctx, all, &word, 4, 12288, &all.version));
  assert(!ag_advise(&endpoint, ctx, all, 4096, keep, &result));
  assert(!ag_trim(&endpoint, ctx, policy, &trimmed));
  assert(trimmed.count == 2 && trimmed.encoded_bytes == 512);
  assert(!ag_cache_info(&endpoint, ctx, &cache));
  assert(cache.retained_bytes == 4096 && cache.saved_bytes == 8192);
  assert(!ag_prefetch(&endpoint, ctx, all, 12288, DRM_AIGPU_DOMAIN_SYSTEM, &io));
  all.offset = 12284;
  assert(!ag_download(&endpoint, ctx, all, &actual, sizeof(actual), &io));
  assert(actual == word);
  assert(!ag_release(&endpoint, ctx));
  assert(!ag_mock_close(file));
  assert(!ag_mock_destroy(device));
}
```

## Working-set fault service

The [SERVICE ioctl](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_service.h)
handles a stalled software transfer as one residency transaction. Check
`DRM_AIGPU_CAP_SERVICE` in QUERY. The offline Linux module and userspace
model share the planner, mapping checks and commit logic. Service
allocates software backing. Hardware page faults, concurrent GPU access,
Linux reclaim and transparent host memory paging remain outside this API.

### What a fault records

On the first miss in a context, the driver retains the transfer kind,
ranges, byte count and current mapping revision alongside the existing
fault ticket. It retains no upload data, fill value or userspace pointer.
Further misses leave that descriptor unchanged. FAULT_GET still reports
only the first absent page. Single-page resolve, cancellation and
prefetch remain available. A context with an outstanding ticket may
have other independently executable commands.

Submit the context, ticket and service policy. Each request rechecks both
ranges, including a destination the original command may never have
reached. An object range with version zero uses the current object
contents. Explicit object versions must still match. Any virtual range
requires the same mapping revision as the stalled transfer. A mapping
change can cancel a virtual fault or make a pending direct fault with
a virtual destination stale. Cancel a still-pending ticket after an
unrecoverable range error.

The demand list describes each distinct managed page, ordered by first
appearance in the source and then destination. Virtual aliases merge
their access bits. Ordinary resident objects need no service and have
no demand entries. The original transfer can cover up to 16 MiB.
More than 32 distinct managed pages, including resident ones, returns
`-E2BIG`. This bound applies to one service request. A longer transfer
can still proceed by successive single-page resolutions if the whole
working set fits.

### Placement and eviction

Resident demand pages remain in their current domain. Each absent
page requests the policy domain, or its own advice when the policy
domain is zero. Unspecified advice defaults to SYSTEM. LOCAL is a
userspace model capability. A strict explicit LOCAL request without
that capability returns `-EOPNOTSUPP`.

EVICT permits displacing resident managed pages from this context
outside the entire demand list. Its priority ceiling, optional stamp
cutoff, optional CLEAN filter and mandatory RETAIN exclusion follow
TRIM. Without EVICT, set the filter fields to zero. The receipt gives
the pre-service free bytes in each reservation, the free combined
capacity after context and global limits capped at 32 pages, and
eligible counts for each domain. A zero eligible count is reported
when eviction is disabled.

By default every absent page must receive its preferred domain.
FALLBACK allows any feasible split. The planner chooses the fewest
evictions, then the fewest deviations from preferences, then the
largest SYSTEM count. Earlier demand pages keep their preferences
first within each domain. Mandatory displacements use the earliest
eligible victims in each domain. An additional combined shortfall
uses the earliest candidates remaining across both domains. The
receipt lists all chosen victims in TRIM order. Every demand and
victim includes the object version and pre-service page state.

Insufficient combined capacity returns `-ENOSPC`. A domain constraint
with no feasible split returns `-EDQUOT`. The planner chooses a split
before testing its encoded storage requirement. It does not replace
a victim or change a split after a codec or allocation failure.

### Atomicity and progress

The driver stages all new pages, restores any saved bytes, compresses
the selected victims and checks all budgets before changing placement.
Restored pages give immediate credit against saved logical and encoded
limits. This permits a swap when a backing quota is full. A failed
plan changes no placement, versions, access marks, stamps, byte counts
or tickets. DRY_RUN performs the same staging and discards it. It
neither reserves pages nor pins a choice of victims for a later call.

Successful commit consumes the ticket and wakes a sleeping mock
executor. It does not execute the stalled transfer. Reissue a direct
operation or drive queues to retry it. The placement is protected
only during the ioctl. Another command may evict a page before the
retry. A second resolver of a consumed ticket receives `-ESTALE`.

The [C17 helpers](../../sw/driver/aigpu_drm/include/aigpu/service.h)
support several levels of control.

- `ag_service` takes a FAULT_GET receipt, rechecks returned ranges,
  accounting, victim ordering and placement decisions, and writes
  its output on success. A malformed reply returns `-EPROTO`. Actual
  commit can precede a transport or receipt failure. Inspect current
  state before retrying.
- `ag_managed_upload` and `ag_managed_download` require exclusive use
  of the fault channel. An existing ticket returns `-EBUSY`. Each
  function advances only the confirmed prefix and carries the returned
  version across retries. An unaligned 1024-byte packet can span two
  pages. Both pages must fit. An exhausted fault budget returns
  `-EAGAIN` with the new miss pending. Resolve or cancel it before
  resuming at the confirmed prefix.
- `ag_drive_managed` dispatches a context until a target queue ticket
  terminates, the dispatch budget ends (`-ETIMEDOUT`), a sweep makes
  no progress without a reported page fault (`-EINPROGRESS`), or the
  service budget ends at a fault (`-EAGAIN`). It may service other lanes.
  A completed target can leave another lane's fault pending. Use one
  dispatcher per context. Each call reports dispatches, commands
  attempted and moved, and confirmed service totals.
- `ag_batch_managed_move` splits aligned moves at 16 pages and all
  others at 15 pages. This bounds each combined source and destination
  working set by 32 pages. It retains memmove ordering and the original
  exclusive access and alias restrictions. The batch builder leaves
  the batch unchanged on failure. Dispatch commits each command
  separately.

Automatic helpers reject DRY_RUN. Their per-call service budget counts
transactions. A zero budget still permits resident work. Reported
committed bytes count newly resident pages, including restores.
Restored and evicted bytes count logical pages. Reclaimed and encoded
bytes count removed and newly saved payloads. Service activity does
not advance the transfer stamp.

### Streaming beyond a reservation

This client uploads and retrieves four pages through a one-page
reservation. The direct packet boundaries stay within a single page.

```c
#include <aigpu/service.h>
#include <assert.h>
#include <string.h>

int main(void) {
  struct drm_aigpu_resources limits = {15, 15, 3, 255, 1ULL << 26, 1ULL << 25};
  struct ag_pci_image image;
  struct ag_mock_device *device;
  struct ag_mock_file *file;
  struct ag_endpoint endpoint;
  struct ag_placement placement = {
    .system_bytes = 4096, .queue_count = 1, .slice = AG_ANY_SLICE,
  };
  struct drm_aigpu_context context;
  struct drm_aigpu_bo object;
  struct drm_aigpu_range start = {0};
  struct ag_pager pager = {
    .policy = { .flags = DRM_AIGPU_SERVICE_EVICT, .priority = DRM_AIGPU_PRIORITY_MAX },
    .budget = 4,
  };
  struct ag_io_report report;
  __u8 input[16384], output[16384];
  __u64 ctx;

  for (size_t i = 0; i < sizeof(input); ++i) {
    input[i] = 1 + i / 4096;
  }
  assert(!ag_mock_image(&limits, &image));
  assert(!ag_mock_probe(&image, 4, &device));
  assert(!ag_mock_open(device, 100, 0, &file));
  assert(!ag_mock_endpoint(file, &endpoint));
  assert(!ag_acquire(&endpoint, &placement, &context));
  ctx = context.handle;
  assert(!ag_buffer_new(&endpoint, ctx, DRM_AIGPU_DOMAIN_MANAGED, sizeof(input), &object));
  start.object = object.handle;
  start.version = object.version;
  assert(!ag_managed_upload(&endpoint, ctx, start, input, sizeof(input), &pager, &report));
  assert(report.service.transactions == 4 && report.service.evicted_bytes == 12288);
  assert(report.service.encoded_bytes == 3 * 256);
  start.version = report.range.version;
  assert(!ag_managed_download(&endpoint, ctx, start, output, sizeof(output), &pager, &report));
  assert(report.service.restored_bytes == sizeof(output));
  assert(!memcmp(input, output, sizeof(output)));
  assert(!ag_release(&endpoint, ctx));
  assert(!ag_mock_close(file));
  assert(!ag_mock_destroy(device));
}
```

## Non-faulting page images

The optional [PAGE_IMAGE command](../../sw/driver/aigpu_drm/include/uapi/drm/aigpu_checkpoint.h)
returns one 4 KiB software page. Check the PAGE_IMAGE capability bit.
The command uses the private object handle of the calling file's
context. The offset must refer to an entire aligned page. A nonzero
range version guards the data just like a direct DOWNLOAD. The result
includes the current data version, protection, domain, full object
extent, cache stamp and page receipt. Fixed allocations have only the
page domain set in that receipt.

This operation does not consume, replace or create a fault ticket.
It leaves access and dirty bits, transfer stamps, counters, revisions,
advice and residency alone. A saved page returns its private encoded
bytes. The software driver encodes a resident page while holding
the same lock that guards mutations. An uncommitted page reads as
zeros and remains uncommitted. A saved zero page and an uncommitted
page are distinguishable through the saved flag. The result describes
a single instant for a single page. For a consistent multi-page
snapshot including placement metadata, arrange exclusive ownership
or pause the writers and pagers for that context.

The [C17 client](../../sw/driver/aigpu_drm/include/aigpu/checkpoint.h)
has five operations.

- `ag_export_page` verifies a complete response, including the guard
  and effective object offset. A malformed reply returns `-EPROTO`.
- `ag_inspect_bytes` reads an arbitrary nonempty object range using
  the first returned data version on successive pages. It reports
  the confirmed prefix, including on a later version mismatch.
- `ag_pack_page`, `ag_check_block` and `ag_unpack_page` implement the
  byte encoding independently of context lifetime. Check and unpack
  require canonical data. A malformed block returns `-EBADMSG` before
  the destination receives any bytes. Keep input and output disjoint.

An encoded page stores two disjoint line masks and up to 4096 payload
bytes. Bit 0 corresponds to the first 64 bytes. In increasing line
order, omit zero lines, emit just the first four bytes for a repeated
nonzero word, and emit all 64 bytes for any other literal. The masks
identify literal and repeated lines. Byte order within each payload
is unchanged. Require the exact encoded length and zero all unused
bytes, including reserved fields. This is a reversible compression
format. It provides no access isolation outside the original context,
authentication, encryption or storage persistence.

The canonical form can be checked without setting up a PCI model.

```c
#include <aigpu/checkpoint.h>
#include <assert.h>
#include <errno.h>
#include <string.h>

int main(void) {
  unsigned char source[4096] = {0}, reconstructed[4096];
  struct drm_aigpu_block block;

  memset(source + 64, 3, 64);
  source[4095] = 7;
  assert(!ag_pack_page(source, sizeof(source), &block));
  assert(block.bytes == 68 && block.repeated == 2 && block.literal == (1ULL << 63));
  assert(!ag_unpack_page(&block, reconstructed, sizeof(reconstructed)));
  assert(!memcmp(source, reconstructed, sizeof(source)));
  block.data[68] = 1;
  assert(ag_check_block(&block) == -EBADMSG);
}
```

The [B2 runtime](b2_runtime.md#sparse-checkpoints-and-migration)
uses this path to checkpoint whole logical allocations, including
mapped aliases. This remains an offline module build and executable
userspace mock. There is no live device or kernel run.
