# Optional P2 clean paired permission mesh

This two-home modeled profile lets either core read either aligned
64-byte half of a 128-byte line in that line's trusted home window.
The older disjoint-window P131 and standalone P132 tests remain
available. Default routes are unchanged.

The real P2 mesh, per-home order queue and the existing paired SRAM
and guarded RS media path remain distinct from the new paired permission
directory. Directory permissions belong to the exact current physical
home, full line key, partition, requester and half. The both-half
permission row is never derived from a legacy single sharer mask. The
older whole-line core fence remains held through the old public
response's actual acceptance; other home traffic can progress
independently.

A GETS earns real clean data first. The coordinator saves that result
and then requests the metadata change. A fresh grant requires the exact
paid verified permission edit, including the sibling's unchanged bits;
an already-reader grant requires an exact authoritative model lookup,
not a fabricated store. A PUTS goes to metadata only. Its WB_ACK
requires the exact selected caller removal and verified SRAM reread.
A denied nonreader mutation does not issue storage, write permissions
or confer rights to the sibling. A final release writes a canonical
zero metadata row without erasing either resident data row.

The isolated coordinator distinguishes model-pin failures from
full-mounted evidence. A malformed or premature exact-looking child
offer must not spend the prior debt. A hard fault observed before the
first public coordinator response offer prevents a new success, while
an already offered response stays immutable. That cut is the slice
boundary, not a promise about when the CPU later sees a mesh packet.
A verified older write is not rolled back, a physically unknown ECC
condition is not assigned a synthetic status, and no new recovery
service is claimed.

The measured mounted case crosses real independent homes while the
first modeled read remains owed. It then acquires both data halves under
one H0 permission way, rejects a wrong-half nonreader release without
mutation, releases the lower half while retaining true upper authority,
and serves a warm upper SRAM hit. Last release clears only the permission
row. There is no dirty or snoop service, general capacity/replacement,
default activation, physical memory qualification or measured
hardware performance in this profile.

## Reproduce

Configure the exact source out of tree for `aigpu-b2-tile` and run
`make wave16-p2-clean-paired-permission-guarded-rs-soc`. The named
target regenerates the exact opt-in projections, checks real RTL
input/tool closure, and freshly builds and runs the mounted scenario.
Its result is independent of the earlier direct build.

The separately checked ingress and coordinator drivers are
`tb_p2_clean_paired_sector_core_guard.cpp` and
`tb_l2_clean_paired_permission_coordinator.cpp` under
`hw/dv/noc_coherence/sim/`. They exercise actual RTL connected to
modeled trusted child pins, not mounted SRAM. Use the exact projected
guard and authored coordinator as tops, respectively, the same
tracked P2 golden packing library, and asserted pinned Verilator.
The coordinator's two deliberate one-site counterfactuals are
test-only and must never be used in the mounted named target.
