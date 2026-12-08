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
reset recovery, or any vendor protection mode.

## Configured modeled evidence

The [scalar and bulk AXI path](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-top.json) passed **14,317**
checks while mounted and **2,095** when the first format
declaration was rejected. On the final beat below 4 GiB, a real RS
repair had to finish before the scalar four-byte masked write and the
waiting bulk read. A high-alias scalar read returned local DECERR
while the true masked write was still owed. After write payment, a
full-beat bulk read and a separate lane-7 scalar read both completed
while the old scalar B stayed held. The high-alias write and wrong-lane
strobe were rejected, and a fresh bulk media read confirmed all 64
merged bytes. Before a rejected format, early scalar W did not fill
its private slot; all four modeled lanes still refreshed.

The patch changed only bytes 56, 58, 60 and 62 after the true repair;
the other 60 merged bytes matched the independently repaired image.
The bulk read on a separate lane paid while the final-beat repair
still owed. The high-alias R did not issue a lower read; the fresh
bulk read after all rejections did. The bulk writer was idle in this
test. Generic Slang/Yosys reported zero structural problems, not
measured area or timing.

```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-u64-top W16_VERILATOR=/path/to/verilator
```
