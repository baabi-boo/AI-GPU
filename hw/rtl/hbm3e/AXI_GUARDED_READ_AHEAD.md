# Guarded AXI read-ahead

This opt-in endpoint exposes a single host AXI port for aligned,
unlocked, full-width INCR bursts. The existing guarded adapter still
owns AW/W/B. The new reader owns AR/R. They use two explicit client
ports of one unchanged beat guard and HBM scheduler. The split adds
no write-beat concurrency and no path around byte-mask handling.

## Read credits and identity

The reader accepts one AR, capturing ID, length and initial byte
address. Burst geometry and its error precedence match the existing
AXI validator: widen the endpoint arithmetic before checking the
window and 4 KiB restriction, and only then normalize to a physical
beat. A rejected burst presents its declared number of zero/error
responses without issuing a read. The accepted original ID is carried
through the final accepted R beat.

Two ordered entries track a reserved lower offer, an admitted request
owed by the guard, or a complete response owed to the host. Occupancy
includes any of these states. Each admitted READ has its client-local
full guard tag. An accepted matching lower response marks the entry
complete; it does not release host credit. Return only the head and
hold ID, data, response and last stable until RREADY. A younger
physical completion can be captured before the older response without
passing it upstream. Third work can be admitted only after an actual
earlier host R handshake releases its entry.

A matching per-beat error reports zero SLVERR for that ordinal only.
A corrected valid beat is still OKAY and can assert the leaf's
observational corrected pulse. A structural terminal inconsistency
never matches unrelated work: diagnose it, preserve already offered
payloads and paid host records, and do not issue further lower offers
after the fault other than an already presented request being held.
Remaining accepted-burst slots that were not issued report errors.
This is not cross-reset stale-response protection.

## Shared masked writes and ordering

The frozen writer captures the real strobes with each accepted W beat.
The shared guard performs the masked read/modify/write and holds the
physical beat until real completion, irrespective of which frontend
issues the next same-address operation. AW or AR acceptance alone is
not a cross-channel ordering contract. For dependent write/read
traffic, consume the real B response before launching AR. An accepted
R response never pays an outstanding write.

This is not full AXI4 compatibility, transaction-wide atomicity,
a coherent/default route, or device validation. Timing is exercised
only at the modeled PHY boundary. The stock controller's physical
geometry, ECC policy and maintenance remain unchanged.
