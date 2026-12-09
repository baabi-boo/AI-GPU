# Tracked shared POST controller and fixed compatibility

P199 makes the previously measured scoped POST engine a tracked RTL
module. The existing fixed-kind owner keeps its port interface as a
thin adapter to that implementation. Each route keeps its own state;
the fourth and fifth still reuse a single mounted instance and writer.
The fixed adapter supplies the established
fixed bounds and retains the epoch of the accepted upper request for
old lower debt. In particular, live page-epoch changes do not retag
the B payment for an already owed write. The old lower interface has
no epoch field and does not distinguish an arbitrary same-kind orphan.

Use the [exact measured source](https://github.com/baabi-boo/AI-GPU/commit/42cd9e7df7de6d061bc871f33ce8f7d2b7c62321)
and a separate RV64 `aigpu-b2-tile` build:

```sh
/path/to/source/configure --xlen=64 --profile=aigpu-b2-tile --osversion=ubuntu/focal
make wave16-dxa-tracked-post-owner \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

The configured mounted proof compiles each new owner role once,
directly from the tracked RTL paths. The enclosing modeled board,
writer profile and driver retain their bounded fixture projection.
The 18 new executions (1,665,196 checks) exactly match prior stdout,
including healthy rearm and two fifth retirements, and the separate
original completion-write B failure that blocks those retirements.

The isolated comparison checks 14 old outputs per sampled owner for
both the original warm and third fixed geometries. It covers 228
whole-pin comparisons in six Verilator cases and 260 in seven actual
four-state Icarus cases. The latter includes a mixed-X raw B kind in
the expected LO debt phase. A single negative edit echoing the live
rather than accepted epoch suppresses old B readiness at time 85,
before a wrong payment; the checker rejects it. The historical
references used by this comparison are reconstructed separately and
never enter the mounted RTL frontier. These are directed comparisons,
not an unbounded equivalence claim. Generic synthesis is structural
only, not timing, area, or physical evidence.

The earlier exact P187 through P198 targets that pin the old fixed
owner are archival. Use the individual measured source linked from
their original evidence, not current master, to reproduce one.
For example, the [P198 exact configured checkout](https://github.com/baabi-boo/AI-GPU/commit/e13cec72ded11f80809957aedc4fa0958f904ffb)
still uses `wave16-dxa-rearmed-scoped-post`. P199 is the current
combined optional proof; neither target changes the default hardware
profile or measures a sixth generation.
