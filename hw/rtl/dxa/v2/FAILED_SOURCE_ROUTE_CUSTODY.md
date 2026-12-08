# Failed-source route custody (P127)

The optional modeled profile records FAILED_ROUTE_CUSTODY in the actual
selector for the selected 128-byte source. The original route remains
active and retains its slot, both epochs, both member sequences, and
the original checked source and metadata windows. The actual binder,
old lender leases, peer record, and earlier failure containment are
preserved. No route, lease, execution slot or memory is freed.

A P126 binder receipt earns authority only when the typed success pays
on its real public handshake and the original binder and stock are
still held. A later command separately identifies the exact retained
route, both member sequences, both windows and the three earlier
receipt tags. The receipt's source identity comes from its own fields;
metadata bounds are taken from the real selected route, not attributed
to the older receipt or to a fresh memory access.

The selector only takes the command from its actual ordinary LIVE
state. The expected selected historical quarantine remains routed to
the same old lender and cannot stand in for, or suppress, a new
current fault. Old healthy clearance still requires ordinary LIVE,
the exact checked release, later sampled old idle and separate
clearance. It does not take such a release in FAILED_ROUTE_CUSTODY.

The new lower ACK is generated only after the actual retained selector
state has been observed; the upper owner independently checks it and
the whole scope. A later current hard or unsafe condition may block
payment without undoing the observed selector state. A public receipt
already offered is held immutable. This provides no bypass, rollback,
restart, media change, capacity reuse, global reader isolation, timing
closure or physical qualification.

## Reproduce

From an out-of-tree configured build with the pinned Verilator, run
`make wave16-dxa-stock-failed-source-route-custody W16_VERILATOR=/path/to/verilator`.
The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-stock-failed-source-route-custody.json)
separates the mounted runs, the separately compiled mounted causal
control, and isolated selector and coordinator evidence.
