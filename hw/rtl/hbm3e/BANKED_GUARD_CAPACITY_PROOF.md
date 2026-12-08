# Separate modeled test: a full guard-to-controller lane

The four-lane physical hold exercised by the banked guarded HBM test
does not establish that a controller's native request queue is full.
This separate comparison targets the earlier dispatch bottleneck:
a genuine already offered lower request must be VALID while READY
is low, because its actual controller slot and original physical
return remain owed.

The comparison should use the same legal traffic, geometry, held
PHY return and independent backing data. In the banked topology,
read retirement on the other lanes must occur while the lane-zero
native offer is still held at its exact address, operation and tag.
Release only the original physical token to free lane zero, then
settle the held native request and verify both expected responses.
The stock shared topology is the unchanged reference: prove the
same held native condition and distinguish true admission at the
stock guard from dispatch at its one native output. Do not infer
blocked data service merely from a paused AXI or model queue.

Refresh is a separate accepted actual command on a healthy lane;
it is not a data token, evidence of completed reads, or proof of
global vendored timing. This comparison qualifies only a deterministic
modeled schedule for the two topologies. It does not claim a hardware
bandwidth figure, a different default route, or a fairness bound for
arbitrary PHY, producer, reset or failed lanes.

## Configured paired execution

The [native queue-capacity comparison](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guard-capacity.json) used the same
four-lane geometry with one native controller slot per lane and a
real held lane-zero return in both topologies. Three peers completed reads during the actual native
VALID-without-READY block in the banked topology. In the unchanged
shared topology, the peers were admitted but none issued or completed
a data read until lane zero could advance. Healthy lane refresh
continued in both, and both drained all five genuine requests.
This is a verification-only checkpoint, not a throughput benchmark.

```sh
make wave16-hbm3e-banked-guard-capacity W16_VERILATOR=/path/to/verilator
```

The banked case passed 1,035 checks over 80 cycles; the unchanged
shared case passed 1,210 over 85 cycles. Those counts describe two
scoped executions, not a speed comparison. The controlled fixture
with a spare lane-zero slot cannot establish the required full-slot
condition and is rejected. No production RTL changes were needed.
