# Production two-port guarded AXI aperture

This optional production module collects the [two-client grant
coordinator](AXI_WINDOW_PAIR_CFG.md), two unchanged [AXI window
drains](AXI_GUARDED_WINDOW_DRAIN.md), and one unchanged shared memory
guard. A platform may instantiate this single RTL module instead
of reproducing the previous test-only wiring. Its two host AXI
ports are indexed, along with their local protocol status. One
trusted configuration stream controls the two local grants. The
real two-lane physical command and return interfaces are exposed;
there is no external native request bypass.

Both port drains preserve their existing full-width AXI subset.
The shared guard still schedules accesses by physical address,
not host port number; the command lane must accept its own
return token and encoded data. The integration introduces no
new queue or configuration register. All children use a common
clock and coordinated reset. Both memory access policies and
external device PHY remain platform responsibilities.

## Reproduce

```sh
make wave16-hbm3e-axi-window-pair-aperture W16_VERILATOR=/path/to/verilator
```

The target reuses the **unchanged** independent coordinator
scoreboard. A separate passive test wrapper binds this actual
production instance, observes accepted child/native interfaces,
and does not drive those internal connections. The fixture covers
both modeled lanes but is not exhaustive per-port/per-lane routing
or a new protocol workload. Passing it does not activate a
default SoC or cache route, prove physical durability or imply
device, timing, foundry or global isolation claims.

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-window-pair-aperture.json) records **3,521 checks
in 201 cycles**, matching the unchanged scoreboard's previous result.
