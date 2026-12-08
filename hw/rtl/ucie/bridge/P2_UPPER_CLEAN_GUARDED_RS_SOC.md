# Upper clean P2 mesh with modeled RS backing

The optional two-node single-die profile exercises upper-sector GETS
through the actual P2 NoC and its home-slice selection, using the paired
stock SRAM rows and banked modeled RS backing. The two typed core-facing
ports are driven by modeled L1 agents, not instantiated application
cores. This path is separate from the default lower-sector-capable P2
SoC.

Only aligned upper 64-byte requests with mask 10, an exact physical
requester, canonical read operands, and the slice's trusted partition
are accepted into the mesh. Bounds use the full address plus an
exclusive 64-byte end, including the last mapped sector before 4 GiB.
An unsupported request can earn an isolated local error even while
media is closed, but no legal upper request enters before the actual
media mount. Fresh same-home requests wait through the old matching
core-side NoC ejection. The individual core and same 128-byte line
remain fenced until its actual public result pays.

The real typed producer labels the reply with its physical home slice.
The core guard checks that label and the original full identity. A clean
Shared success can carry normal corrected-data status. A matched
no-data modeled media failure is a clean NACK; genuine typed uncorrectable
ECC maps to a poisoned ERR through the existing NoC codec. No actual SRAM or directory UE was injected in the mounted runs. The
isolated guard tests exercised the shape of modeled ERR/UE records.
Different-line same-home and cross-core same-line contention were
measured at the isolated guard; the mounted run instead exercised
independent crossed homes and a held same-core public response.

Writes, lower siblings, snoops, PUTS, modified authority and recovery
are not part of this profile. The line-keyed directory cannot represent
independent writable half-line ownership. Typed local route and storage
status are observations at their actual slice edge, not evidence of a
later per-core receipt by themselves. This RTL/model profile does not
establish physical HBM behavior or timing closure.

The optional typed lane is a reversible projection of the older
lower-sector lane. The inherited authorized-write state definitions are
still present in the projected source, but its actual command
admission accepts only upper GETS with zero data and no PUTM authority.
No write state is reachable from an accepted command in this profile.
The paired P117 endpoint and banked RS backing themselves are unchanged.

## Reproduce

In an out-of-tree configured build with the pinned Verilator, run
`make wave16-p2-upper-clean-guarded-rs-soc W16_VERILATOR=/path/to/verilator`.
The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-p2-upper-clean-guarded-rs-soc.json)
separates the mounted checks and the isolated ingress owner tests.
