# B2 Linux device control and PCI harness

The experimental driver in [sw/driver/aigpu_drm](../../sw/driver/aigpu_drm)
shares its PCI decoder, context and slice accounting, event journal,
memory management and ioctl handlers between a Linux DRM module and an in-process
mock endpoint. The adapter serializes state changes with one device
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

The following `client.c` admits two queues, reads the context event and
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
implicit variable-length tails. The mock and client functions return
zero or a negative Linux error number. Kernel ioctls use ordinary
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
  RESUME requires an empty stopped or faulted slice. Only an
  administrator can mutate state.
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
file close releases the table, resident pages and objects even when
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
managed range. Prefetch allocates zeroed missing pages, migrates
resident pages while retaining data, marks and versions, and leaves
matching pages in place. The migration counter includes only actual
moves. Discard explicitly drops contents, clears managed page marks
and advances the data version once if any resident pages were dropped.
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
