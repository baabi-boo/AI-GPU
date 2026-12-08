# Opt-in prepared RV64 execution from guarded HBM

`VX_dxa_v2_rv64_guarded_role_pair_exec_tile` supplies both stock RV64
instruction ports directly from the boot-provisioned guarded HBM
fabric. It deliberately has no external instruction response or
board-supplied instruction-drain port. This option uses two actual
P71 instruction endpoints, not a board image lookup or a program
counter substitution. The P68 board-prepared and P70 boot-provisioned
external-I options keep their existing public interfaces and external
instruction ownership.

All three forms elaborate one shared implementation. The compatibility
fabric facade for the older two retains its exact I, boot and runtime
surface and instantiates the shared core with internal I disabled.
The disabled configurations have exactly five (P68) or six (P70)
guard clients; the exec build has eight. Runtime DXA retains clients
0..2, ordinary D 3..4, and cold provisioning 5. Each stock instruction
port uses its own P71 client at 6 or 7. The real controller, reservation
table, model-facing PHY ABI, and finite token witness for boot builds
are shared throughout. Nothing switches controller state at mount.

## Map and boot entry

There is exactly one stock instruction port per role in this exec
configuration. The private interface has one port per core, not a
multi-port link with unused stock ports tied off. P69 writes and
verifies the two ordinary-D windows and one compact statically
configured prepared pool. Inside that pool, `EXEC_WINDOW_BASE/END[0]`
and `[1]` are distinct 64-byte-aligned, nonempty code ranges; invalid
static layout cannot mount as a usable exec tile. Dynamic DXA payload
must be inside the prepared pool and disjoint from **both** code
ranges. The full descriptor window stays outside the entire prepared
pool, not just the submitted payload. The two D ranges also stay
disjoint from the prepared pool; only the cold requester can write
the code ranges in this topology.

A common bind requires each role's full RV64 PC and entry to be
four-byte aligned, representable at the stock physical address
width, and inside its own code range including the complete 64-byte
beat. The unmodified role tile still checks the true startup packet
and owns its existing build and launch sequencing. Each actual
physical fetch is independently checked by P71. Stock fetch already
narrows architectural addresses before they reach the new ports.
The full-address checks therefore apply to bind, not arbitrary
post-boot architectural branch targets; this is not CFI, executable
virtual-memory enforcement, or cryptographic secure boot.

The compiled fixture prepared pool `[0x50000,0x50400)` (16 beats),
including role 0 code `[0x50000,0x50100)`, role 1 code
`[0x50140,0x50240)`, and the runtime payload grant
`[0x50240,0x502c0)`. The first instruction beats land on different
physical channels. The independent D windows `[0x30000,0x30100)` and
`[0x31000,0x31100)` each cover four more beats, for 24 provisioned
beats in the compiled cold sequence.

## Real instruction debt and failure

Every stock ordinary fetch uses its own protected real guard READ,
selects the requested 32-bit word, and returns the complete stock
tag. The independently observable `instruction_owner_drained` is the
true P71 debt qualification, not its visible `instruction_ingress_empty`.
P66 also retains its own stock I pending/return counters and all
other DMA, control, identity and D prerequisites. The DCR read
receipt still depends on both actual stock I and D local flush
responses. No instruction cache or shared invalidation is implied.

An instruction fault raises a separate, held per-role typed receipt
and guards the whole runtime against reuse. Stock has no instruction
error sideband here: the leaf parks the affected fetch rather than
fabricating an opcode or a successful flush. A healthy instruction
that was already offered, true lower requests and debts, and the
original DXA raw/member evidence are never withdrawn to make an error
look settled. An unrelated real DXA media error still reaches the
original typed recipient and is not classified as instruction poison.
A receipt or TXBAR paid before a later fault is not rolled back.

The boot-qualified memory proof still requires actual host acceptance
and the existing registered physical closure before binding can begin.
No source here promises independent physical training, cache coherence,
VM, cross-reset replay protection, default use, or hardware timing.
Recovery coordinates chip, guard/controller and PHY state and requires
a new complete boot image proof.

## Configured evidence and limits

From an out-of-tree configured build, run the three independent modes:

```sh
make wave16-dxa-rv64-guarded-role-pair-exec-tile W16_VERILATOR=/path/to/verilator
make wave16-dxa-rv64-guarded-role-pair-boot-tile W16_VERILATOR=/path/to/verilator
make wave16-dxa-rv64-guarded-role-pair-hbm-tile W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-tile.json) binds the healthy eight-client
run and the byte-identical observable outcomes of the independent
five- and six-client workloads. Only passive fixture paths were adapted
in those older modes. All three lint/translation runs preserve the 11
exact inherited stock diagnostics, with zero new warning entries. The
three independently compiled controls check selected instruction data,
role-local instruction delivery, and real I-flush completion.

The eight-client success exercise does not qualify invalid bindings,
integrated instruction media-failure containment, cross-window instruction
faults, or rollback. Its initial full-width entry checks are not post-bind
high-PC CFI; the stock fetch path truncates the PC. No compressed-stock-ISA,
cache, VM, default routing, or physical-device behavior is qualified.
DMA and control lane attestations still exist.

## Separate modeled instruction media-failure check

The [paired RV64 instruction media-failure test](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-media.json) passed
**72,268 checks**. A matching physical failure on the
role-1 instruction read produced one held, typed fault and no stock
instruction. While runtime admission stayed closed, the independent,
already-issued role-0 EXIT read completed normally. The fixture left
a separate genuine D write and the failed instruction's stock debt
outstanding; it did not certify group retirement or reset recovery.

From the configured build, run:

```sh
make wave16-dxa-rv64-guarded-role-pair-exec-media W16_VERILATOR=/path/to/verilator
```

This is a distinct verification-only qualification. It does not imply a
core architectural exception, a completed old peer workload, or new
physical device coverage; the healthy eight-client gate remains separate.
