# Selected high QIDs in the optional CP dry run

`VX_cp_b2_signal_queues` still defaults to a two-slot bank and execution
paths for QIDs 0 and 1. Set `WIDE_BANK=1` to use the same stock register
bank with 64 configuration slots, and choose two distinct, in-range
`QID_0` and `QID_1`. The interface still has exactly two real execution
paths: their ring, event-owner and completion channels are unchanged,
and their head/sequence state is routed only to the selected QIDs.
Unbound slots have no execution path; the stock capacity field reflects
the bank's geometry, not how many engines are present.

The model uses a separate, full-width CP-local control endpoint. It tests
the 8 KiB address convention and never alters the legacy shim, root MMIO
routing, default CP, register bank or host port widths. Queue commands are
ordinary EVENT_SIGNAL only. Queue-local rearm, WAIT, a merged memory
fabric and a runtime or hardware-visible 64-queue capability are out of
scope.

## Verification

```sh
python3 hw/dv/cp_b2/test_cp_b2_signal_queues_high.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator
# Separate, unchanged published default check:
python3 hw/dv/cp_b2/test_cp_b2_signal_queues.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator
```

The high runner uses the pinned published two-path transport scoreboard
without altering its source files. It generates three build-only views
with the two control offsets and the wrapper parameters bound to
(59,60), (61,62) and (0,63). The high-only fixture also checks complete
selected register readback, head ownership and the reset state of all
62 unbound slots. A fifth normal event on only one path requires
different MMIO retirement counts, so equal counts cannot hide an alias.
It preserves the original checks for real doorbell commits and enables,
wrapped ring fetches, actual EVENT_SIGNAL AXI acknowledgments, and both
legacy completion writes in order under independent backpressure.
