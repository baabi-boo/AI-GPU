# Passive CP completion observer

The opt-in observer watches the retire inputs and acceptance from the stock
`VX_cp_completion` writer, and the AW, W and B handshakes on its dedicated AXI
write port. It does not drive or stall the writer, the engines or AXI, and does
not change stock MMIO, queue reset, ingress, host completion memory or the
existing CP compositions.

The stock writer captures each retire's sequence and completion base when it
first sees that queue valid, before raising ready for its eventual drain FIFO
admission. The observer captures queue ID, a supplied generation label,
sequence and base at the same first-valid boundary; it records transactions in
the order the stock writer later accepts them. It expects one full 64-byte
write at that captured base, followed by the second full 64-byte write at
base + 64. An ordinary terminal report waits for both write responses; a nonzero
response on either leg must not count as an acknowledged success.

## Connection and receipt contract

- Keep the observation boundary at the dedicated writer, before a crossbar
  remaps IDs or mixes another client's traffic. The current writer sends one
  pair at a time; each line is ordered AW then W then B. Each accepted AW must
  be INCR, length zero, size 64, with the writer's same ID across the pair.
  Each accepted W must be last, full strobe, sequence in the low 64 bits and
  zero remaining data. The corresponding accepted B must echo the AW ID.
  The captured base must be 64-byte aligned and admit both lines without wrap.
  Merely seeing VALID without READY does not consume a transaction.
- Supply the actual writer FIFO depth to `WRITER_FIFO_DEPTH`. The observer
  stores at most that many accepted records plus one active pair; per-source
  first-valid shadows are separate. It accepts one actual retire handshake
  per cycle and can release a tracked pair on the same edge. The retire
  source holds valid until acceptance. `retire_qid` is the caller's assigned
  logical queue ID for that source, not an AXI ID. `retire_gen` is a caller
  label, not an epoch allocator; a subsequently presented label or live
  completion base does not change an already captured shadow.
- `watermark_update[i]` pulses when source `i` has a matched second B;
  `watermark_valid[i]` and the fields hold that latest terminal receipt until
  replaced, invalidated, or reset. `watermark_ok[i]` requires two OKAY
  BRESPs. Both response codes are retained even when one or both is non-OKAY.
  A later receipt can replace an earlier one, so this is a snapshot with an
  update pulse, not an unbounded receipt stream or proof that all earlier
  receipts succeeded. There is no monitor consumer READY or stock backfeed.
- Contradictory retirement, debt overflow or mismatched AXI phase, shape
  or ID invalidates all receipt trust and latches `observer_fault`. The
  fields remain for diagnosis, without valid or success bits. The stock
  writer continues independently. Use coordinated reset of writer, observer
  and modeled responder to re-establish their common transaction boundary.
  Do not attach midstream or assume unilateral reset can reject stale B.

A modeled AXI receipt identifies observed writer handshakes, not when host
software, caches or device memory can see a line. This observer is not a fence,
queue-wide drain, reset interlock, ingress actuator, or device/runtime
qualification. It deliberately does not check upstream event or memory writes.

## Standalone verification

Run only in a fresh out-of-tree output directory with approved disk headroom:

```sh
python3 hw/dv/cp_b2/test_cp_b2_completion_observer.py \
  --out-dir "$(mktemp -d)" --verilator /path/to/pinned/verilator
# Add --yosys /path/to/pinned/yosys for a separate coarse structural check.
```

The harness instantiates the **unmodified stock writer** with two retire
sources, a four-entry stock FIFO and a nonzero fixed AXI ID. An independent
model checks the accepted AW/W payloads and controls actual B timing and codes.
The scenarios include equal sequences at two distinct selected QIDs; a live
generation/base change after first valid under real full-writer pressure;
independent AW/W/first-B/second-B waits; success and all combinations of
first/second non-OKAY legs; and acceptance concurrent with the prior pair's
second B. A held second B is canceled only by coordinated fixture reset. Two
local off-contract controls use a wrong observed BID and misaligned captured
base, respectively; both require sticky diagnostic invalidation without
changing or stalling the stock writer. Last legal nonwrapping two-line base
is checked after recovery. A compile failure is not a control pass.
