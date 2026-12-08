# Optional ownerless dirty-resident read drain

This local profile extends the typed coherent slice without changing the
default route or any earlier profile. It lets an ordered GETS return a
resident dirty lower sector only after paying a backing WRITE, when the
real directory evaluation establishes that the sector has no external owner. The no-snoop and bounded lower-sector
scope remain. It does not qualify the full mesh, device timing or persistence.

## Ownership and exact payment

A real ordered GETS can enroll in the drain path only from its captured
no-hit, invalid, no-owner directory result. The eligibility bit is private
to the real projected controller and is not a public requester input.
A clean hit takes the familiar read path; a miss uses the normal backing
READ and clean install. GETM and other callers are not enrolled. In
particular a requester that would need to recall a real Modified owner
is still refused, and a dirty no-owner GETM does not receive a clean grant.

For an enrolled true dirty hit, the leaf reads the real selected bank row.
The real decoded resident bytes form an exact full-strobe WRITE through the
existing same-slice typed owner. The old complete directory and data
transition boundaries are distinct. A posted offer is not payment. Only an
accepted matching success receipt for a genuinely earlier accepted request
permits the one selected dirty bit to clear, its metadata parity to update,
and real clean payload bytes to be returned. Both raw SRAM rows and the
sibling's dirty state remain independent. Corrected decoded bytes may be
forwarded without modifying their stored SRAM codeword; this is not scrub.

A matching WRITE failure keeps the resident bytes and old dirty state.
It returns explicit zero-data non-success; the projected controller
invalidates only its newly allocated directory transient before NACK.
An early, wrong, or otherwise unowned receipt does not acquire payment
eligibility. Identical replay after complete identity reuse is outside
the scope of this profile. There is no claim of automatic recovery or
rollback of media operations.

## Reproducibility

New exact source-bound projectors derive the optional leaf, lower backend
and frontend modules from pinned prior sources. Generated copies are not
added to the production line count. The earlier leaf, front-end bindings,
default routing and independent prior test targets remain unchanged.

## Measured acceptance

The [optional ownerless dirty-resident read drain](../../../../docs/project/evidence/b2-wave-16/w16-p2-typed-coherent-rs-resident-drain.json)
passed **25,128** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-resident-drain`. A genuine resident PUTM
left dirty data in the real cache. A later ordered lower-sector GETS with
no directory owner returned that data only after a matching modeled
backing WRITE paid. In a separate run the matching WRITE error preserved
the dirty SRAM row and invalidated only the new directory transient before
returning NACK. The directed mounted workload was on slice 0, not the
default route or physical HBM. Generated copies are not counted as new
production lines.
