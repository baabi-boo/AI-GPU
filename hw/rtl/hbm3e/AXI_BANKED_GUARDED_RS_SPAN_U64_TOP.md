# Optional scalar and bulk AXI on one mounted RS span fabric

This opt-in integration adds a separate 512-bit AXI bus with bounded
eight-byte scalar transactions to the modeled 4 GiB RS span fabric. The
bulk writer and the two independent bulk read owners retain their P93
connections and full-beat support. All share one registered storage
format and one real four-lane guard; there is no second memory image.
Foreground clients 0, 1, and 2 are the existing bulk clients, client 3
is scalar, and clients 4–7 are lane-local patrols.

The scalar wrapper suppresses public readiness and private AW/W/AR
offers before the registered mount. In particular, a W offered before
AW cannot fill the scalar engine behind a closed mount. B and R come
from the original queues, not from the gate. An accepted lower
corrected-return indication is diagnostic by actual direction; it does
not itself certify that an upper operation completed or that data is
durable. An open declaration is not a cache flush, identity binding, or
cross-port transaction fence.

The original scalar leaf and its old top remain unchanged. The
source-bound opt-in scalar engine extends the guard beat width from
an allowed maximum of 25 to 26. Its widened exclusive-end validator
checks the full aligned address before the guard conversion. The final
valid word is `0xfffffff8`; an accessible, coincident low beat does not
make a high byte address legal. WSTRB must fit its addressed 8-byte
bus lane, and R uses that original lane with all others zero. The guard
serializes earlier ownership of the same beat and implements actual
masked RMW; neither host's data phase imposes a global bus order.

This does not change product defaults, authorize wider AXI feature
claims, or qualify physical memory, foundry implementation, coherence,
reset recovery, or any vendor protection mode. Directed native evidence
is pending.
