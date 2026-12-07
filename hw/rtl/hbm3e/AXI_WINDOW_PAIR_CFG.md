# Two trusted AXI windows over one shared HBM guard

The optional coordinator admits a single configuration at a time
for two existing AXI window drains. It tracks the active half-open
byte interval and read/write permissions for each of those two
ports. Read-only grants may overlap. When an active peer and the
proposal share a byte and either grants writes, the result is a
local conflict. Neither active grant changes in that case. Meeting
at an exclusive endpoint is not overlap.

A valid non-conflicting proposal, revocation, or malformed
configuration is forwarded only to the selected actual window
drain. That leaf retains its existing semantics: it waits for
accepted old AXI work and returns the native window configuration
result. The coordinator updates its mirror only on the same
matching actual response handshake the host accepts. It does not
buffer an early response that could apply the native grant early.
Invalid and revoked grants clear only that target. An unexpected
unsolicited result cannot transfer or spend another port's debt;
coordinated reset remains necessary for missing or poisoned results.

The other configured port can continue already admitted AXI work.
An upstream source must not misattribute a request that never
transferred into one of these ports. Pairing services does not
add a global allocator, access policy for external masters, cache
flush, timeout, replay protection, or rollback. Existing per-beat
AXI rules and no-op handling are not extended to a full AXI
compliance claim. There is no default or physical PHY claim.

## Reproduce

```sh
make wave16-hbm3e-axi-window-pair-cfg W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-window-pair-cfg.json) records **3,521 checks in
201 cycles**. Both local conflicts targeted port 1: one when the peer already held
a writer grant, the other when port 1 proposed a writer. The two AXI
read addresses were accepted together
under actual overlapping read-only grants, not two configuration
requests. Local conflicts preserved the previous grants and their
real reads. The later writer waited for the old read and the
revocation receipt, then committed and read back data from the
physically encoded word stored in the model.
