# Wave 17 preparation: event ownership, two modeled queues, and local address geometry

These checkpoints verify optional event-ownership, two-queue logic and
an independent combinational local address decoder.
**Wave 16 remains `in_progress`, and Wave 17 remains `not_started`** in the
[program ledger](b2_program_ledger.json). The default GPU and stock command
processor do not instantiate these optional modules.

## Optional event owner

[`VX_cp_b2_event_owner`](../../hw/rtl/cp_b2/VX_cp_b2_event_owner.sv) associates
each accepted command with its requesting client until the shared event
resource really completes. An offer remains stable until acceptance.
The stock event unit sees one grant per accepted offer, and its terminal
`done` produces only the owning client's result. A held result prevents
that client from reissuing but does not block another eligible client.
This requires exclusive ownership of the resource and coordinated reset.

The [scoreboard and scope](../../hw/dv/cp_b2/README.md) use two clients,
the unchanged stock event unit, ordinary `EVENT_SIGNAL` operations and a
modeled AXI write partner with normal OKAY responses. In **10,029 checks**,
76 events were accepted and 76 writes saw both address and data handshakes,
75 AXI write responses and 75 stock terminal pulses occurred, and 74 results
were delivered to clients. Coordinated reset canceled one active event
before its acknowledgment and one completed, unconsumed client result.
Reset does not roll back a memory side effect. The bench separately
stalls offers, AXI responses and client results; it verifies per-client
association and round-robin order under the directed contention cases.

### Reproduce the event-owner test

From an out-of-tree configured build, with the pinned Verilator 5.050
and slang-enabled Yosys:

```sh
make wave17-cp-event-owner W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The target retains fresh evidence under `W17_CP_EVENT_OWNER_OUT`. It
compiles the real stock event unit with strict lint and active RTL
assertions; generic mapped synthesis and `check -assert` cover only the
owner and its arbiter. The [source-bound evidence](evidence/b2-wave-17/w17-cp-event-owner.json)
binds the stock and new inputs, generated profile headers and actual compiler
dependencies. This is not the whole-wave SoC simulation or a formal proof.

## Two-queue `EVENT_SIGNAL` dry run

The [opt-in dry-run wrapper](../../hw/dv/cp_b2/SIGNAL_QUEUES.md) instantiates
the real stock AXI-Lite register bank, two ring fetch/unpack/engine paths,
the optional owner above, the stock event resource and the stock
completion writer. The two ring masters, event master and completion
master connect directly to the test model, not the default CP fabric.
The sink supplies only normal successful AXI responses.

The asserted simulation passed **1,883 checks**: 22 accepted full-word
control writes, eight accepted ring reads, eight event acknowledgments
and 16 completion acknowledgments. Four commands retired per queue.
Two full-line completion writes were independently acknowledged per
command. The test stages low tail words before high-word commit, checks
global and per-queue enables, and exercises physical ring wrap and
independent write acknowledgment stalls.

From an out-of-tree configured build with pinned Verilator 5.050:

```sh
make wave17-cp-signal-queues W16_VERILATOR=/path/to/verilator
```

The target retains strict lint and asserted simulation receipts per run
under `W17_CP_SIGNAL_QUEUES_OUT`. The
[source-bound evidence](evidence/b2-wave-17/w17-cp-signal-queues.json)
separately records a generic pin-wrapper map and two compiled wrong-route
tests rejected by the scoreboard. Those are supplemental checks, not
part of the named target or the whole-wave SoC or formal gate.

## Optional CP-local aperture geometry

The [standalone decoder](../../hw/dv/cp_b2/QUEUE_APERTURE.md) checks a full
16-bit CP-local byte address against an 8 KiB zero-based aperture. It
preserves the low global and queue block geometry and places the four
additional geometric queue blocks, IDs 60–63, at `0x1000–0x10ff`. Word
hits require four-byte alignment. Addresses outside the 8 KiB window
cannot alias the low map. Geometry does not define which aligned
register words inside a mapped block are implemented.

The asserted simulation passed **284,826 checks** covering every one of
the 65,536 local byte addresses, including 64 aligned words for the
four additional blocks. The bench separately made 4,096 real AXI-Lite
reads from the unchanged stock register bank using 60 reference queue
blocks to cover the entire old window. That elaboration is for
comparison only, not a stock configuration change. Generic Yosys
mapping and structural checks covered just the new decoder.

```sh
make wave17-cp-queue-aperture W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

From an out-of-tree configured build, the target retains receipts under
`W17_CP_QUEUE_APERTURE_OUT`. The
[source-bound evidence](evidence/b2-wave-17/w17-cp-queue-aperture.json)
also records separate compiled negatives for a clipped extent, unaligned
global hit and high-bit alias. The optional decoder does not change the
4 KiB default window, allocate queues, or attach a bus or runtime.

## Two selected high QIDs in the `EVENT_SIGNAL` model

The [opt-in wide-bank model](../../hw/dv/cp_b2/SIGNAL_QUEUES_HIGH.md)
binds the two existing execution paths to selected IDs in one unchanged
stock 64-slot control bank. It uses a separate modeled CP-local
endpoint, not the stock root MMIO aperture. Unbound slots have no
execution path; they retain stock configuration semantics. The
standalone geometry decoder above is not instantiated in this model.

The three asserted cases, **59/60, 61/62 and 0/63**, passed **4,907
checks each**. Each observed 30 accepted control writes, nine ring
reads, nine event acknowledgments and 18 completion acknowledgments.
Posting one additional event to the first selected path distinguished
its five retirements from the other path's four. The bench checks the
programmed selected fields and sequences and sampled quiet defaults of
the unbound slots, not every register word. The separate exact default
0/1 receipt still passes its 1,883 checks with 4/4 retirements.

```sh
make wave17-cp-signal-queues-high W16_VERILATOR=/path/to/verilator
```

The out-of-tree target runs all three high pairs and writes fresh
asserted Verilator receipts under `W17_CP_SIGNAL_QUEUES_HIGH_OUT`.
See the [source-bound evidence](evidence/b2-wave-17/w17-cp-signal-queues-high.json).
For pair 59/60 only, a separate coarse Yosys/Slang structural check
reported no problems. Two separately compiled crossed bindings failed
the intended sequence and ring routing checks. These are supplemental
checks, not a mapped synthesis result or part of the named target.
The three pairs are the tested scope; this does not validate arbitrary
pairs, expose a runtime 64-queue capability, or change default behavior.

## Still open

Use only ordinary `EVENT_SIGNAL`, configured aligned rings and independent
event/completion storage regions, and hold bases until both modeled
completion writes finish. The busy bit and sequence register are not
proof of drain or shared memory visibility. Only coordinated top-level
reset is in scope, not queue-local MMIO reset or rollback. These
checkpoints do not verify `EVENT_WAIT` liveness, bus error/status propagation,
a device MMIO aperture, 64 queues, persistent CTA dispatch, runtime
changes, MIG, PCIe/IOMMU, a coherent SoC, or physical integration.
