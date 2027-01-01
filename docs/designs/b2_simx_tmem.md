# Tensor memory experiments in SimX

Use these standalone C++17 models to explore bank placement and
backpressure on raw tensor data. The differential tests compile the
repository modules directly through Verilator. They measure the component
interfaces below. They leave the processor, runtime and production RTL
unchanged. No processor performance, hardware qualification or wave
completion follows from these comparisons.

## Run

Start from the source root with an available Vortex tool directory,
Verilator, GNU Make, Python 3 and a C++17 compiler. Configure a separate
build tree.

```sh
src=$PWD
mkdir -p ../build-b2models
cd ../build-b2models
"$src"/configure --xlen=64 --osversion=ubuntu/focal --profile=aigpu-b2-tile \
  --tooldir=/workspace/vortex-3.0.2/tools
make -j1 -C tests/unittest/simx_b2 run-tmem
```

The individual `run-tmem-layout` and `run-tmem-storage` targets run native
and differential checks. To build just the native executables, request
`obj/tmem_layout` and `obj/tmem_storage` instead. The tests use
deterministic data and run without a device.

## Choosing a layout

[location.h](../../sim/common/b2/tmem/location.h) exposes a 128 by 512
array of 32-bit cells. Each of the 32 banks has 1,024 words of 64 bits.
A logical byte offset is row major. A physical offset is bank major.
Use `cell_at` only for aligned logical offsets. Use `locate` to select
the physical word and half. Bits 0 through 4 of the column select the
linear bank. The low 3, 4 or 5 bits of the row XOR into that index for
the 32, 64 and 128 byte swizzles. Column bit 5 selects the half. The
row and the upper column bits select the word. The inverse requires
the original swizzle.

For eight cells on rows 0 through 7 of the same column, `compare` reports
a peak bank demand of eight for linear placement and one for all three
swizzles. It recommends the smallest swizzle attaining that minimum.
The valid mask restricts the comparison to active lanes. Inspect
`shared_bank`, `shared_word` and `shared_cell` separately to distinguish
bank pressure, two half accesses to the same word and exact aliasing.
Demand counts lanes before any merging or arbitration.

[Mapper](../../sim/simx/b2/tmem/mapper.h) evaluates all eight addresses
even when individual lanes are masked, matching the combinational path of
[VX_tmem_swizzle_addr](../../hw/rtl/tmem/banks/VX_tmem_swizzle_addr.sv).
Use `advance` and `registered` for the clocked path. The optional inverse
port decodes independent physical addresses. The round trip flag always
checks the forward mapping. The operation counter counts active lanes.

## Moving element bits

[lanes.h](../../sim/common/b2/tmem/lanes.h) moves raw fields without
numeric conversion. The wide form of pack selects two fields from
32-bit slots. The ordinary form selects four from 16-bit slots for FP4
and FP8, or 8-bit slots for FP6. BFloat selects the high 16 bits of
each wide slot and passes ordinary data through. Unpack reconstructs
the selected fields and zeroes unused bits in converted lanes. Reserved
three-bit encodings follow the hardware defaults. Values outside the
port widths are rejected.

[Formatter](../../sim/simx/b2/tmem/formatter.h) models
[VX_tmem_layout_xform](../../hw/rtl/tmem/ctrl/VX_tmem_layout_xform.sv).
Read the current output and validity before calling `advance`. Pass a
null input for a bubble. Hold a request until the returned acceptance
flag is true. Single-beat requests can replace a retiring result on the
same edge. A tiled request needs eight accepted rows. The first row
selects the descriptor and tag. Only the low 32 bits of each lane enter
the tile. Drain produces eight columns and blocks new input until the
last column has entered the output register. A downstream stall holds
the current output stable. The operation count advances when the last
output is produced, even if it has yet to retire. Reset discards
partial tiles.

[MapStream and TransformStream](../../sim/simx/b2/tmem/stream.h) expose
bounded `requests` and `results` channels with registered credits.
MapStream adds a one-entry hold register so a blocked result cannot be
overwritten. Stream occupancy and transfer counts describe the internal
boundary. For a complete run, drain all expected outputs, check local
occupancy and wait for the platform to become idle. A partially supplied
tile can still be waiting for data when all channels are empty.

## Coverage

The [native suite](../../tests/unittest/simx_b2/tmem/layout.cpp) checks
each cell and inverse, all byte masks, alignment errors, conflicting
lanes, raw fields and interrupted tiles. It drives two streams at depths
1, 2 and 7 with independently stalled consumers.
The [RTL comparison](../../tests/unittest/simx_b2/tmem/layout_rtl.cpp)
covers all 262,144 coordinate and swizzle pairs in 32,768 address edges,
including both output selections, random masks and reset. It exercises
all 256 layout descriptors and a further 100,000 randomized input
decisions with stalls, bubbles and interruptions. It compares handshakes,
every output lane, tag and operation count at the component boundary.

## Bank storage and error reporting

The [Hsiao codec](../../sim/common/b2/tmem/hsiao.h) protects each
64-bit data word with a high check byte. Data columns use all 56
three-bit combinations in lexicographic order and the first eight
five-bit combinations. The check bits occupy positions 64 through 71.
Injection XORs a mask into the encoded word before storage. Decode
corrects any single flipped bit and detects every double flip. Larger
patterns can alias a valid syndrome. A clean report cannot certify the
absence of arbitrary multi-bit corruption.

[Bank](../../sim/simx/b2/tmem/bank.h) reproduces the synchronous
[SRAM bank](../../hw/rtl/tmem/banks/VX_tmem_sram_bank.sv) with two read
ports and a third internal port. Use `observe` to inspect a cycle with
the proposed inputs, then `advance` to apply one edge. Both return the
pre-edge decision. Discard this decision on a reset edge. A read samples
the new word if a write commits to the same address. Inactive outputs
can show the raw contents of a previously selected address. Check
validity even when the syndrome is nonzero.

An all-byte write commits immediately. A nonempty partial write reserves
the following edge to combine enabled bytes with decoded old data.
This commit survives a change to the power input. A scrub needs an idle
write port, an unused second read port and no other scrub in progress.
A correctable scrub result schedules a lower-priority writeback. A
newer commit to the same word supersedes the repair. A zero-byte store
can coincide with a pending repair. Activity counts accepted reads,
stalls, collisions, injections and separate observations on the ordinary,
merge and scrub paths. The internally observed merge status is extra
simulator visibility.

### Uncorrectable partial write

The `merge_from_bad_word` test in the
[direct comparison](../../tests/unittest/simx_b2/tmem/storage_rtl.cpp)
reproduces a failure on the unmodified bank. Write zero to word 7
with a mask flipping data bits 56 and 57. A read reports an
uncorrectable error. Next, write `0x5a` to byte zero only. The bank
retains the corrupt high byte and computes fresh parity over
`0x030000000000005a`. Both the forwarded read and the subsequent
read return this value with syndrome zero. The merge controller has
no external uncorrectable response for the old word. This finding
applies to the isolated bank with fault injection. A hardware fix
and its qualification remain open.

[CheckedBank](../../sim/simx/b2/tmem/checked.h) offers a serialized
client policy for a private, continuously powered bank. Before a
nonempty partial update it reads the old word and checks its status.
It prevents intervening writes by admitting one command at a time. If
the preflight fails, it returns the error without issuing a write and
the bad word remains detectable. A full replacement can recover the
word. A failed load returns zero data with the error status. An
explicit scrub acknowledges correction only after writeback. The
completion reports the old word's integrity when examined. A store's
injection flag records a requested nonzero fault in the new word.
Use `CheckedStream` for bounded transport and stalled consumers. The
policy costs extra cycles and does not change any hardware path.

The [native tests](../../tests/unittest/simx_b2/tmem/storage.cpp) cover
all single and double faults on 32 words, every mask, superseded repairs
and reset. A separate byte-level reference follows 12,000 commands at
each of three channel depths. The RTL comparison checks the
[encoder](../../hw/rtl/tmem/banks/VX_tmem_ecc_enc.sv) and
[decoder](../../hw/rtl/tmem/banks/VX_tmem_ecc_dec.sv) with and without
an output stage, then compares the bank before and after every edge.
The final workload replays the checked client's requests against the
same RTL. The client is a simulation component.

## Lane arbitration and forwarding

Run `make -j1 -C tests/unittest/simx_b2 run-tmem-routes` in the
configured tree. The standalone routing components operate on eight
lanes and 32 banks. To form a logical request, use `read_cells` or
`write_cells` from [transfer.h](../../sim/common/b2/tmem/transfer.h).
They place each active half and its byte mask before arbitration.
`collect_cells` selects the requested halves and masks missing and
failed results to zero. Keep the response flags for error reporting.

[ConflictQueue](../../sim/simx/b2/tmem/conflicts.h) accepts a group
when empty, then retains any unissued lanes. A deferred group keeps
the input blocked through its last issue cycle. A ready bank can
serve multiple readers of the same word or combine disjoint byte
updates to that word. Peak demand counts requests before combining.
The cycle counter measures deferrals, including unavailable banks.
These quantities can differ even on a single group.

Feed granted lanes to the [crossbars](../../sim/simx/b2/tmem/routes.h).
ReadCrossbar associates replies by bank after a fixed delay of 1 to
4,096 cycles, with one cycle as the default. Missing responses do
not extend this delay. Multiple words for one bank would select the
first address and return the same data to all lanes. Check `conflicting`
when driving this component directly. WriteCrossbar reports rejected
lanes and the contributing lanes of each issued word. A ready bank
accepts a zero mask without a physical write.

[Forwarder](../../sim/simx/b2/tmem/forward.h) takes two bundles of
read addresses, physical updates and merge state. For one-cycle
responses, the order of increasing priority is previous writes,
an active merge at issue, issue-cycle writes and a merge committing
at return. Full issue-cycle writes and merge replacements suppress
the original error flags. A prior write on its own leaves them intact.
The [direct test](../../tests/unittest/simx_b2/tmem/routes_rtl.cpp)
compares read and write arbitration, read latency of one and three
cycles, write combining and forwarding on 171,000 edges across six
Verilated instances. The [native tests](../../tests/unittest/simx_b2/tmem/routes.cpp)
check lane conservation, progress with available banks, overlapping
updates, priority rotation and byte selection. These comparisons
cover individual blocks independently of a complete bank array.
