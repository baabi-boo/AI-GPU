# Private guarded RV64 role-pair tile

This named opt-in tile contains two independently wired stock KMUs, two
single-world guarded islands and one guarded role-pair binder. The actual
local core ID is 0 in both worlds; the physical lane distinguishes them.
It does not modify the stock socket or add an MMU, shared/coherent cache,
CDC, native runtime API or physical HBM implementation.

- A host bind transfers once, only while both real KMUs and their physical
  paths are idle and the pair binder can accept the exact identity. The
  captured PCs, entries and member sequences program twenty named stock
  DCR words per KMU. Grid, block and cluster are one; reserve full stock
  LMEM; complete one quiet configuration edge before the common real
  start. The KMUs, not the tile, produce the actual accepted packets.
- I/D ports are fixed slices per physical lane; they retain stock requests
  and response tags. Each lane wires its real P53 mailbox, direct stock
  old-phase WCTL, TXBAR and stock LMEM DMA privately. The two LMEM DMA
  masters are deliberately internal to the pair binder. The three external
  native guard clients serve metadata write, metadata read and payload read
  distinctly; no external port supplies a projected role or native terminal.
- Board DCR is local stock MPM read and cache-flush write/read only. Use
  local ID 0 for reads and pair each flush write with its real completion
  read before sealing the old owner. Under a live lease a local flush may
  run after its real P53 ACK and core/LSU idle, even while ordinary posted
  traffic remains to be retired.
  No KMU writes from this port reach a held packet. A refused DCR command
  receives no synthetic reply; diagnostic signals distinguish it.
- Each matching tagged board drain can transfer only with that lane's
  actual P53 ACK, sustained island transport quiet, KMU idle and no
  outstanding DCR control debt. The downstream witnesses must refer to
  this owner, include accepted posted transactions, and remain valid
  through reuse. The public acceptance and P64's exact matching acceptance
  are the same edge, with READY independent of VALID. Neither peer nor
  raw acceptance is used as a replacement. A true failed result still
  permits authentic local ACK/drain. Each paid lane closes new control
  until common retirement or coordinated reset.
- The host reads the unchanged raw P41 receipt and both independently
  captured member receipts. A real host acceptance is recorded once;
  the pair accepts that credit on a later edge. On a subsequent eligible
  common edge, both native members retire together and the tile rechecks
  physical closure before releasing its outer lease. A good receipt is
  not permission to reuse the physical grant.
  If control/transport violates a post-certificate boundary, the tile
  keeps the outer lease and diagnostics instead of withdrawing or repeating
  the response. A known failed receipt may settle but cannot release the
  grant. Severe local/transport faults can require coordinated reset
  without a fabricated missing receipt.

All core/board traffic here is assumed synchronous and independently
qualified for ordinary-memory, control and guard retirement. These files
do not certify a PHY, cache hierarchy, stock socket, or product runtime.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-role-pair-tile W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-tile.json) records 54,293
checks in 2,514 cycles. Two successful groups each ran
both stock kernels; a third matched modeled source error left both
32-byte write prefixes. Wrong full epoch and sequence inputs were
held with drain VALID low to verify refusals without issuing invalid
traffic. It did not inject a late physical violation after a lane
sealed or a corrupt receipt from the frozen trusted pair binder.
Both memory backings are modeled, not physical-device measurements.
