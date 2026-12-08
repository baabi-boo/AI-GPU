# Private guarded RV64 instruction memory

`VX_dxa_v2_rv64_guarded_instruction_mem` terminates one stock RV64
port-0 instruction stream without a cache. It accepts only ordinary
four-byte instruction fetches and the actual stock local DCR flush
token. The backing port is one READ-only native client of the existing
64-byte HBM beat guard. The optional leaf does not select the default
core memory route, supply or authenticate firmware, connect a CPU by
itself, or claim physical qualification.

## Requests and guard debt

* A stock fetch has `rw=0`, zero attributes and request data, all four
  byte enables, and clear tag selector bit 0. Its stock word address
  is converted to a byte address without truncation. The complete
  containing beat must be inside the static, aligned half-open grant
  `[WINDOW_BASE, WINDOW_END)`, with the exclusive end at most
  `0x80000000`. Only then is it converted to a 25-bit physical beat.
* There is one accepted request at a time. The leaf keeps the complete
  original stock tag and the selected four-byte offset. It holds the
  dedicated native READ offer under backpressure, with zero data and
  strobes. The rotating native tag advances only on guard acceptance.
  A true terminal must match both that paid tag and the READ operation;
  a valid echo before the owed phase cannot retire the request.
* A matched clean response supplies exactly the selected 32-bit word,
  held with the full original tag until the stock consumer accepts it.
  A genuine nonerror corrected read supplies its corrected word and
  gives an observational pulse at the matching native edge. There is
  no cache-line reuse or assumption of different stock tags for
  different accepted fetches.

## Stock DCR and drained state

The original `VX_dcr_flush` on stock port 0 inserts a read-like request
whose only asserted attribute is flush, with zero address/data, complete
post-arbiter tag `1`, and byte enables zero or one. Only that exact control
envelope can return a local zero-data response. It must wait for any
earlier accepted fetch's real lower debt and held upper return to settle.
It is never an HBM operation or an architectural instruction word; both
full and L1-only forms fence only this uncached link. There is no cache
invalidation, cross-client fence, or general ISA fence claim.

`ingress_empty` means no currently visible stock offer, not that the
last memory operation has retired. `owner_drained` also requires no
accepted or held debt, no current lower echo, and no quarantine. A
future enclosing owner must still combine this with its other stock,
control and physical obligations.

## Fault contract

The stock instruction interface has no error sideband. The affected
fetch or control is parked instead of fabricating an opcode, zero read
success, exception, or successful flush. The independently held
`fault_*` record reports the first fault and survives host pressure:

| Status | Meaning |
| --- | --- |
| 1 | Unsupported stock request shape |
| 2 | Whole fetch beat outside the original grant |
| 3 | Matched real lower media failure |
| 4 | Foreign/early echo or malformed lower terminal |

Fault operation 0 is FETCH, 1 is a flush-shaped request, 2 is a
malformed nonflush request, and 3 is an unowned native error/echo.
A malformed or out-of-grant stock request carries its original full
tag/byte address, and an affected owned fetch carries its saved pair.
An unowned echo has zero tag/address. Quarantine immediately prevents
new post-fault work. A previously offered native request and its true
debt are preserved, and an already offered clean stock result stays
immutable until accepted. Wrong tags or operations do not pay that
debt, and a later paid terminal never upgrades a poisoned fetch. A clean
result already offered before a new fault is not a new success.

This leaf assumes a single dedicated guard client and coordinated reset
of the core-producer and the actual guard/controller/physical return
path. Reset is not a media write or proof against indistinguishable
same-token replays after reuse. There is no VM translation, coherent
instruction/data relationship, shared-cache or default boot path.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-instruction-mem W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-instruction-mem.json) records 3,112
checks in 461 cycles. It includes the last legal
fetch word, real held return and DCR ordering, corrected and failed
memory outcomes, and separate extra return cases with real matched
transport still owed. No processor, cache hierarchy, MMU or physical
media is qualified by this isolated test.
