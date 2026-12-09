# Connect the actual warm handoff and booked POST writer

The optional mounted path instantiates one tracked composition at the stock
16-bit-address, 32-bit-data AXI-Lite boundary. The existing cold/warm handoff
connects the existing writer to the actual queue interface. Its registered warm route
enables only prospective lane admission. The original booked lane still
controls readiness for its own held B. No new owner state, typed scope
authority, or default hardware selection is added.

A strict directed connected simulation checks 40 observations, including 14
pre-handoff lockout samples across split AW, W and B activity. The original
cold LO and HI pay before the held warm request can book. One real scoped LO
traverses the connected write interface, with four samples holding the
original fixture-supplied error B despite another lane's readiness. Its
rightful owner accepts that same B on exactly one edge. The isolated compiled
guard bypass fails on the first post-reset sample, at simulation time 4,
before a premature book is sampled.

The independent connected generic map checks 94 properties at 17 observation points
of one fixed 18-step stimulus and rejects the bypass at SAT step 2. It includes raw
cold AR/R forwarding while a warm B is held; it does not claim a separately
completed CSR read. The connected boundary is still not a whole-board mapped
or physical-hardware qualification and the warm word trial is not a complete
scoped POST. The full optional mounted model repeats 26 exact traces
(2,762,962 checks and 113,240 cycles), retaining both routed-ownership
controls. The distinct narrow cold run repeats seven executions and 24
baseline files without enabling this composition.

Measured source: [`dfcdaab`](https://github.com/baabi-boo/AI-GPU/commit/dfcdaab438e5d479d92b361902fdc1103cb59021). From a prepared out-of-tree B2 RV64 build:

```sh
make wave16-dxa-handoff-post-gates W16_VERILATOR=/path/to/verilator W16_BMAP_YOSYS=/path/to/yosys
make wave16-dxa-handoff-post-transport W16_VERILATOR=/path/to/verilator W16_P195_IVERILOG=/path/to/iverilog
```

[Evidence hashes](evidence/b2-wave-16/w16-dxa-handoff-post-transport.json).
