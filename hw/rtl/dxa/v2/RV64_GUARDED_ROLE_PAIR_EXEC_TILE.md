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

For the bounded example, use prepared pool `[0x50000,0x50800)`,
role 0 code `[0x50000,0x50100)`, role 1 code
`[0x50140,0x50240)`, and payload within `[0x50240,0x50800)`.
The two first instruction beats land on different physical channels.
The whole pool is 32 beats, including the gap. Two separate 16-beat
D windows plus the pool fit within the existing P69 boot tag budget.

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

## Evidence to require

Keep P68 and P70 behavior/causal regressions exact, with only the
necessary passive paths through the unchanged compatibility facades
retargeted to the real common core. Separately, boot two real stock
kernels with different code images written entirely through the real
client-5 provisioner. Require real client-6/7 reads and stock I results
before executing CLAIM, WAIT and ACK; no external I test responder.
Check overlapping opposite-channel progress, actual full DCR I/D
receipts, typed group result with true stock SRAM contents, and that
retirement still requires true local transport and host consumption.
Compare compile-time controls that bypass the program or payload
scope checks. Distinguish a genuine instruction media error, a real
DXA data-prefix failure, and a denied cross-window instruction offer.
Run warning-free lint and exact physical-model simulation before
recording the new gate. A source-only draft is not that evidence.
