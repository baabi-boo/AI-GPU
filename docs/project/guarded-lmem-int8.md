# Guarded LMEM-to-TMEM INT8 import

The optional mounted proof consumes two ordinary host-authored DXA
descriptors and their payload files. It takes the INT8 operands from the
modeled stock CTA0 local memory, not from a host copy. This is an RV64 B2
pre-silicon model and does not change the default runtime, authorize a
physical transfer or qualify hardware throughput.

## Fixed record and ownership

A must stage as plain rank-one contiguous 8-bit data, 64 elements, unit
byte stride and zero origin, without compression or swizzle. The optional
wide DXA profile retains the stock destination start at `0x03c`. The
checked wire descriptor and source aperture rules are unchanged. B is a
separate ordinary stock job whose terminal also must pay before import.
Its payload supplies neither matrix: both the left and right operands
come from A's 64-byte resident record.

The permit receives the two original accepted stage records and original
host-completion handshakes. A must report a successful child result with
both selected CTAs notified and exact `[64,0,64]` byte counts. Both
original completion words must be acknowledged with OK status for both
slots. A correctly held but unaccepted completion provides no lease.

Before switching port ownership, the exclusive LSU lease lets any
already-visible host read and its accepted reply drain. A new diagnostic
host request cannot overtake a snapshot permit. CTA1 and CTA2 remain on
their original LSU routes. The held prior-host-debt behavior is
verified in the isolated lease fixture; the mounted CLI waits to offer
diagnostic host reads until the import has resolved. The snapshot accepts three genuine
tag-matched four-bank replies: `4 + 32 + 28` bytes of rows 1, 2 and 3 at
the fixed destination. Malformed or unowned replies do not authorize
partial operand publication.

## Store and compute

The existing tensor memory allocates private region 1 for warp 2. The
64-byte snapshot is one native store to TMEM row 3, columns 0–7. The
store owner waits for its original matched ACK and all eight observed
full-word bank writes with exact word address and data. Neither an ACK
alone nor a bank valid offer publishes a tile. The later native load reads those same eight
64-bit words and supplies both operands for the signed 4×4×8 INT8 dot product. The
first four eight-byte words hold A rows; the next four hold B columns,
with K0 at the least significant byte. The output is the actual sixteen
I32 array cells.

The optional simulation routes the real accepts; it does not feed the
expected tile, substitute a fabricated memory receipt, or claim rollback
after a real accepted write. The measured pre-import denials accepted no snapshot reads,
tile ST, tile LD or array work. Allocation is eager, so this does not
mean zero TMEM activity.

## Run the named proof

From an out-of-tree `aigpu-b2-tile` RV64 build:

```sh
make wave16-dxa-lmem64-tmem-i8 W16_VERILATOR=/path/to/verilator/bin/verilator
```

The proof regenerates its mounted executable and authors its own
descriptor/payload fixtures. The ordinary profile and historical
evidence remain bound to their original source revisions. Generated
projection copies of older stock modules are not counted as new
production lines.

## Verified scope

The [evidence](evidence/b2-wave-16/w16-dxa-lmem64-tmem-i8.json) binds the mounted proof to [`b7af193`](https://github.com/baabi-boo/AI-GPU/commit/b7af193f01f41550c318c5bff1f01fecde6605ec):
290 checks across six host-tool invocations and five mounted simulator
runs, with the original A and B
reports accepted at modeled cycles 2536 and 3011 in both positive cases.
The first actual snapshot request came at cycle 3013. These are
reset-relative simulator cycle counts, not measured hardware timing.

The separate `make wave16-dxa-lmem64-tmem-leaves` target verifies the
permit, LSU lease, snapshot and checked-store leaves with asserted
native fixtures and generic synthesis. The optional mounted proof
verifies the real stock memory and compute chain rather than treating
those isolated fixture inputs as physical memory observations.

```sh
make wave16-dxa-lmem64-tmem-leaves W16_VERILATOR=/path/to/verilator/bin/verilator W16_YOSYS=/path/to/yosys
```
