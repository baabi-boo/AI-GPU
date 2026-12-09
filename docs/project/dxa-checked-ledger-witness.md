# Public checked ledger evidence

The bounded optional route now consumes two read-only generation
ledger outputs instead of reading private checked-job state.
Pair intake requires both independently paid successful ingest
reports, two paid metadata beats per slot, both accepted stages, and
a quiet raw intake frontier in the booked scope. The host lookup
matches a retained successful slot's ticket, job epoch and tag. It
does not grant a requester, pay a held report, or imply dispatch,
stock retirement or a new drain seal. The separately paid POST grant
and exact retained scope still control host admission. The modeled
board still observes other raw pins hierarchically; this cut replaces
only the two private ledger-policy reads.

Use the [exact measured source](https://github.com/baabi-boo/AI-GPU/commit/9aa9684f5f2620d8f43a5cdbfb8ba2be257327f5)
and a separate configured RV64 `aigpu-b2-tile` build:

```sh
make wave16-dxa-checked-ledger-witness \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

The added mounted case is a deliberate observation-loss test, not a
storage fault. The second successful intake report really pays at
stock; the fixture omits that one edge only from the ledger. Both
stock stages pay and the staged tail reaches 640, while the ledger
still has mask 1. The qualified and retired tails stay at 512,
without a fifth scoped POST or its AXI-Lite AW/W/B.
A separate compiled control allowing the staged pair to stand in
for that missing receipt instead exposes POST readiness at cycle
5057, before any unauthorized upper transfer can pay.

All 19 predecessor results match byte-for-byte (1,809,976 checks).
The added veto case has 123,739 checks, and the isolated asserted
ledger test has 376 checks across 18 cases. Generic synthesis retains
both live outputs with no new state. No physical, default deployment
or sixth-generation qualification is claimed.
