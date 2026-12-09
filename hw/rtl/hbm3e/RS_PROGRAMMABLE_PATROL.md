# Optional programmable patrol windows

The new synthesizable window lease records a trusted epoch and its exact
beat-aligned endpoints. A fixed protected aperture limits the request.
An accepted lease retains the widened 33-bit half-open interval, beat
count, and rotated lane mask until the original matching owner has
earned retirement. An ordinary denied candidate does not raise a
protocol fault. A malformed internal handoff sets a sticky fault
without spending someone else’s lease. There is no same-edge turnover.

The derived optional AXI profile uses the existing guarded logical-RS
lane service. Its periodic cadence adopts the lease only on an actual
ARM acceptance and waits for a qualified paid report before retiring an
owned round. A valid report held by its consumer is not a release or a
global fence. The previous fixed patrol profile and default routes are
unchanged.

## Measured scope

- Lease unit: 10,336 checks across 1,042 vectors, including the half-open
  4 GiB boundary, lane wrap, retained ownership, and epoch reuse.
- Cadence unit: 58 additional checks with synthetic stock handshakes.
- Mounted proof: two clean epochs selected one and two patrol beats;
  the original stock AXI path completed two independent reads while the
  corresponding old maintenance reports were held. Five PHY reads were
  also observed at the native boundary; they are the same reads, not
  ten transfers.

| Modeled checks | Cycles | Selected patrol beats | Stock AXI replies |
|---:|---:|---:|---:|
| 6,811 | 375 | 3 | 2 |

No write, modeled repair/fault-concurrency, physical memory qualification,
or hardware timing claim follows from this clean workload. The derived
product and board are generated from exact stock sources. Their copies
do not count toward the production-line target.

From a separate RV64 `aigpu-b2-tile` build with the pinned Verilator, run
`make wave16-hbm3e-rs-programmable-patrol`. The target recreates
both unit proofs and the mounted model, recording the exact 23 Verilator
input roles and native archive.

- Configured source: [`ee9d34c`](https://github.com/baabi-boo/AI-GPU/commit/ee9d34c625f97aa7c2eb7ddfb99d029cf3a7d891)
- [Measured evidence](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-rs-programmable-patrol.json)
