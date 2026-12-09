# Tracked scoped AXI-Lite writer

The optional guarded DXA model now compiles the scoped writer directly
from tracked RTL. A stateless adapter keeps the original cold writer
port list and kinds 0–5. The active warm board alone enables fixed
kinds 6 and 7. Its typed full-ticket planner still only constructs the
bounded QID0 LO and HI writes; this is not unrestricted CSR access.

A command captures its own word and identity, holds the AW and W
offers independently, issues a registered taken notification after both
halves pay, and forwards the original later B exactly once. Late
unsolicited read-channel responses cannot retract an already owed genuine result,
but a premature ID-less B is not made authentic by a later application
of a new B value. No arbitrary recovery is claimed.

Use the [exact measured source](https://github.com/baabi-boo/AI-GPU/commit/882ba0a2dc7b4ec49ef99b590455f697847719bb)
and a separate configured RV64 `aigpu-b2-tile` build:

```sh
make wave16-dxa-tracked-axil-writer \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

The optional mounted execution directly opens the scoped writer and
matched all 18 prior raw cases (1,665,196 checks); the enclosing board
and driver are still bounded fixtures. The separate narrow cold
standalone compiles the real guarded host transport, legacy adapter,
scoped implementation and planner via the normal source list. Its
seven actual CLI invocations matched all 24 files in the earlier ECC-era
measured corpus (275 checks), including ordinary real readback and pre-dispatch refusal.

The isolated asserted legacy test ran 847 checks in eight scenarios;
the scoped test ran 279 in five, including a 64-bit value that crosses
the 4 GiB word split in the isolated writer fixture only. Changing just
the offered typed-result epoch from captured to live is rejected at time 182
while B is held. The additional fixed-interface binary SAT comparison
covers arbitrary binary inputs through steps 2–16 after one reset,
not unbounded or four-state equivalence. Generic synthesis is flat
structural only. No default deployment, sixth generation, or physical
performance is claimed.

Earlier exact runners that pin the prior writer or source list are
historical: retain the specific measured checkout in each original
receipt. In particular, [P199](https://github.com/baabi-boo/AI-GPU/commit/42cd9e7df7de6d061bc871f33ce8f7d2b7c62321)
keeps the exact prior combined optional test. The ordinary cold
`wave16-dxa-guarded-sim-test` source-list flow remains supported.
