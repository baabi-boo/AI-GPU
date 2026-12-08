# Optional P2 upper clean reader release

This opt-in profile extends the P129 two-node, one-die real RTL mesh
with clean upper-sector reader release (PUTS). It keeps the exact P129
upper GETS storage lane, guarded RS backend and modeled PHY below the
profile boundary; it does not enable release in the separate P129 profile
or change any default route.

## Ownership and response contract

A syntactically legal request comes from the existing bound physical
core and is routed by the checked home and upper address. This transport
owns the registered request and response identity, preserving the existing
same-line/core ordering until real public response payment. Its frozen NoC
codec conveys the normal all-zero PUTS data tail. Packet data is not a
write to storage.

A well-formed PUTS does a real ordered lookup. A release is authorized
only by the current valid clean shared directory entry at that address,
with the requesting core's actual sharer bit, no dirty/owner state and
an exact remove-one result. On success the real update targets the
original directory way, preserving another current reader, or invalidating
the entry on the last release. The invalid entry is not a byte-zero
directory or data erase: it retains non-authority metadata. The typed
WB_ACK/I is clean and zero-data and waits for the exact directory-update
edge; it is not inferred from a held request, an order retirement or
any storage response.

Vacant or foreign-sharer releases may use the genuine directory lookup
and retire their order record, but cannot change architectural directory
permissions or touch the data path. The policy rejects a corrected lookup
on PUTS with a clean NACK before any requested permission change; detected
uncorrectable directory results can return only the matching canonical
ERR/I shape to the original source. The mounted exercised media error is
a separate modeled upper READ error, **not** a hardware or injected
directory/SRAM ECC event.

## Qualification boundaries

A later GETS can allocate a new directory entry from the preserved warm
paired upper SRAM row without a new backing READ. A release itself never
issues an SLC access, bank install, source writeback, snoop or PHY read or
write. The old semantic NACK may touch directory recency through a lookup;
it is not a claim that the lookup made no internal observations or changes.

The option is upper-only and clean; it provides neither mixed-half
ownership nor dirty writeback, remote snoops, multi-die, service recovery,
default routing, measured memory behavior or real hardware qualification.
The test does not provide general replay immunity after a subsequent
acquisition. Pre-silicon evidence only: no silicon, FPGA or foundry signoff.

## Reproduce

Configure the exact checkout out of tree for `aigpu-b2-tile`, then run
`make wave16-p2-upper-clean-release-guarded-rs-soc` in the configured
build directory. The target creates the optional profile outside the
source tree, verifies the unchanged parent roles, and runs the mounted
lifecycle, matched modeled read failure, and wrong-first declaration.

For the separately checked leaf, use the named run's exact
`derived/upper-release/VX_p2_upper_clean_release_core_guard.sv`
and its `configured/hw` include directory. Build the guard as top with
assertions, `VX_noc_pkg.sv` and `VX_l2_moesi_pkg.sv`, and link
`tb_p2_upper_clean_release_core_guard.cpp` and `p2_golden_ref.cpp`.
Run it with no argument, `--same-line`, `--wrong`, and `--early`.
These are isolated guard pin stimuli, not mounted injected ECC events.
The `derive_p130_upper_release_lifetime_control.py` control
changes only the same-line predicate in a fresh output directory;
the same driver in `--same-line` rejects prospective readiness at
cycle 3 before the younger request is sampled. The control is not
production RTL.
