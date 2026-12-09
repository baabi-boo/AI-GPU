# Trusted guarded host transport

The optional P168 transport connects the P167 host session to the stock P165
typed queue on one modeled clock. It does not expose a CP ring opcode, a BAR
address map, a generic register window, or DMA authorization. An external
trusted binder owns the actual profile and protected aperture. Default
runtime, register file and guarded queue modules are unchanged.

- Upper command capture copies an immutable packet into the bridge. A later
  paid disposition reports an actual lower offer take or an unissued
  rejection. Capture is not a lower handshake or original operation result.
- The initialization command owns four fixed stock AXI-Lite words, with
  separate AW and W transfers and a real B for each. A stop between words
  reports the actual paid prefix as interrupted instead of canceling a word
  already paid. Local AXI writer booking is irrevocable before either outer
  half. Ordinary trust or stop loss does not withdraw a locally booked
  word. The mounted late-stop case drains a remaining half after real LO W;
  a malformed lower bus event can instead block progress. The bridge never retries.
- Boot ownership stays live while accepted seed commands feed it. Capture of
  the fourth seed is not credit when a matching third write fails. The
  original BOOT report pays independently of the younger unissued disposition.
- A typed receipt is matched against the original stored full identity and
  shape before its lower and upper handshakes. Separate causal gates preserve
  older BOOT/ingest receipts and require the real HI B before allowing HOST
  to pay, even if the real HOST result is already offered. The full stock
  service payload is forwarded intact; P167's separate C++ result abstraction
  still records the completion header, not the entire per-CTA report.
- Bridge park fences fresh management work. It is not a claim that already
  posted stock work is retracted or a slot is automatically freed. Actual
  stock transport failure remains distinct from the shared coordinated reset.
  A malformed lower bus event may leave an ambiguous old ownership outstanding;
  only coordinated reset starts a new session.

| Fresh modeled case | Checks | Actual boundary |
|---|---:|---|
| Two ordered jobs | 25,596 | Six fixed stock writes, true W-first LO and AW-first HI, genuine HOST held eight cycles behind unpaid HI B, two paid completions, 20 CTA writes, 27 independent LSU reads |
| Third seed write reports media error | 3,081 | Four upper seed captures, three true lower seed accepts, two successful stored writes; original boot terminal and unissued fourth seed pay separately |
| Second-slot upper metadata media error | 6,742 | A stays staged; no LO/HI or dispatch |
| Wire-valid second slot with invalid span | 6,760 | Both beats read cleanly; original P32 denies B and no doorbell is issued |
| Matched second host completion B error | 14,737 | One actual dispatch and typed failure, no younger dispatch or slot reuse |
| Invalid management command | 773 | One explicit rejection, no stock AW/W/B, ingest or boot |
| Late stop after LO W | 7,306 | Old LO's remaining AW and B drain, but no HI, no dispatch and both stages remain |
| Stop between setup words | 962 | One real paid word reported as an interrupted prefix, with no younger setup/boot |

The independent writer fixture passed **847** checks in **8** default
two-state scenarios; optional four-state branches were linted, not executed.
Do not add those checks to **65,957** mounted checks. Isolated generic
Yosys/Slang synthesis of [the flat writer boundary](../../../dv/hbm_de/p168_axil_writer_synth_scope.sv)
produced a 27-port, 109-cell design with no unresolved drivers or latches.
That does not qualify the composed bridge, place/route, timing or silicon.
The packaged proof mounts unchanged stock memory behavior; it is not PCIe,
physical HBM, measured host coherence, deployment, or reset recovery.

Run `make wave16-dxa-guarded-transport W16_VERILATOR=/absolute/path/to/verilator`
from a fresh out-of-tree RV64 `aigpu-b2-tile` build of the exact configured
source linked below. The target rebuilds and explicitly installs both
host archives and freshly compiles the mounted and isolated writer runs.

Configured source: [`27a2d08`](https://github.com/baabi-boo/AI-GPU/commit/27a2d081eefebd27709bafcc3fc60862d898d608). [Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-dxa-guarded-transport.json).
