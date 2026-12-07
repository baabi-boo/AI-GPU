# DXA v2 direct CTA row to stock LMEM

`VX_dxa_v2_cta_lmem_bridge` is an opt-in endpoint for the existing DXA v2
`cta_req_*` / `cta_commit_*` ports. Connect one `dma_bus_if[i]` directly to
one distinct `VX_lmem_unit.dma_bus_if` with `DMA_ENABLE=1`. Index `i` is the
supplied dense logical CTA ID, not a warp, SRAM bank, stock allocator slot or
global address. The bridge does not generate a multicast: the already existing
DXA engine iterates the descriptor mask and emits ordinary single-CTA rows.

## Contract

- Use a common clock and matching formatter geometry. `ROW_BYTES` is
  `NUM_BANKS * WORD_SIZE` at each stock endpoint and matches the DMA interface's
  `DATA_SIZE`. `ENDPOINT_ROWS` is `SIZE / ROW_BYTES`; the DMA address is a
  stock **row index** of width `$clog2(ENDPOINT_ROWS)`, not a byte address.
  The incoming row width is `LMEM_ADDR_WIDTH - $clog2(ROW_BYTES)` and can be
  wider. All endpoints in one bridge use the same row geometry.
- The adapter saves one request and validates its **original** CTA ID and
  row before narrowing. IDs at least `NUM_CTA`, rows at least
  `ENDPOINT_ROWS` and a zero strobe produce one held error commit with the
  original ID and no DMA offer or write. A successful row forwards one
  request on its selected endpoint, with `rw=1`, unscaled row, each
  strobe/data byte in the same lane, and benign zero stock tag and attr.
  The actual stock bank strobe determines which bytes change.
- In the stock unit, `req_valid && req_ready` on this very port is the
  write edge: `dma_fire` drives the corresponding SRAM row address, data
  and all selected byte enables. Writes do not issue DMA responses. The
  bridge raises its registered success on the following cycle and holds
  valid, original ID and error under commit backpressure. It cannot take
  another row until that result transfers. Do not place a FIFO or shared
  arbitration endpoint between the bridge and the stock unit: ingress
  acceptance would no longer witness the physical RTL bank write. This
  interface is not a general-purpose DMA read or response route.

This is a local modeled binding only. Drive ordinary common initial reset;
no live reset/cancellation protocol, copy rollback, barrier delivery, ISA
or default-core integration is added. An error has no side effect for the
rejected row; it does not undo any earlier row of the same command.

## Standalone verification

```sh
python3 hw/dv/hbm_de/test_dxa_v2_cta_lmem_bridge.py \
  --out-dir "$(mktemp -d)" --verilator /path/to/pinned/verilator
```

One model instantiates the unmodified DXA v2 normal engine and CTA row
formatter, the bridge, and three **actual** stock LMEM units, each configured
as four 8-byte banks, 32-byte rows and 4 KiB (rows 0–127). An independent
modeled GMEM source returns five known words to a legal rank-1 descriptor with
mask `101`. There are five 4-byte writes per selected endpoint spanning two
partially filled rows, without a second source read per CTA. The fixture
counts actual DMA offers/grants and stock RTL per-bank RAM write strobes,
and reads from the independent stock LSU
ports before returning one deliberately held CTA commit. Reported done bytes
must be `{20,0,20}` in endpoint order; the unselected endpoint and neighboring
bytes/rows are checked against seeded sentinels.

With the engine idle, a separate test-only mux injects partial direct rows at
both legal boundaries on endpoint 1 and checks the held error cases for CTA
ID 3, rows 128/255, and a zero byte enable. The DMA port remains direct in
both test modes. The fixture seeds all 384 stock rows via LSU stores and
checks every row before and after the DXA and raw exercises, plus two reads
while the first returned commit is held. No fabricated memory array stands
in for the bank RTL. The pinned strict simulation uses one host compiler job,
no PCH, and an empty out-of-tree run directory with approved disk headroom.

The stock RAM loader redefines four existing RAM macros and the stock
popcount helper shares a file with its parent module. The original strict
lint log (SHA-256
`b359bba72ff210db53a2804381da32c770139a3c96a4b419c6c9328a7bb28fe9`)
stopped before compilation on exactly those five diagnostics. The local test
keeps `-Wall --assert -DASSERTIONS` and logs all diagnostics unfiltered.
`-Wno-fatal` lets the runner make the exit decision without disabling any
warning: both lint and translation/build must return zero and emit the five
exact stock records with pinned source bytes, source locations and message
content. Any other, changed, missing or repeated warning, a compiler error,
or a failed scoreboard still fails the run. This is not a warning-free
claim, and the exception does not apply to other targets or source paths.
