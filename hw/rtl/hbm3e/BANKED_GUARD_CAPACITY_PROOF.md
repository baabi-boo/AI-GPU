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
