# Optional programmable patrol on coherent P2

P154 combines the existing checked two-endpoint patrol lease with the
real single-die coherent P2 route. It does not change the default,
the older fixed-aperture coherent profile, the AXI profile, or the
coherent SoC’s typed backing-return ownership. This integration
uses an exact reversible projection rather than duplicating production RTL.

The trusted aperture remains `[0x2440, 0x2500)`. The clean named model
admits two separate epochs: one beat at `[0x2440, 0x2480)` in lane 1,
then two beats at `[0x2480, 0x2500)` in lanes 2 and 3. A second ARM
stays offered while the original first report is held. It earns a
new epoch only after the old report is paid; the old payment edge
does not also admit the new ARM. Every reported count and mask
comes from the actual stock lane/report path.

A coherent peer retires while the second session’s lane-2 modeled
read is unpaid. After the lane work is paid, the target refills from
the original backing path and then hits warm without another backing
read. The actual second patrol report remains held across those
coherent operations. The two report holds last 12 and 190 modeled
cycles. Those cycle counts are fixture observations, not timing
or throughput promises.

| Modeled checks | Modeled cycles | Maintenance rounds | Native reads | PHY reads | Coherent replies |
|---:|---:|---:|---:|---:|---:|
| 5,155 | 691 | 2 | 5 | 5 | 3 |

The native and PHY columns describe the same five reads at different
boundaries. No write, fault, repair, physical memory, or foundry
validation is claimed.

From an out-of-tree RV64 `aigpu-b2-tile` configuration, run
`make wave16-p2-guarded-rs-programmable` with the pinned Verilator.
The runner derives the exact sources and checks 137 recorded input
roles, including tool-side files as well as HDL.

- Configured source: [`889d689`](https://github.com/baabi-boo/AI-GPU/commit/889d6899f8528a1c0c3a69e6ff42a38026a4de65)
- [Measured evidence](../../../../docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-programmable.json)
