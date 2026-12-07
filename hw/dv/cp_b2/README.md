# Optional command-processor event owner

`VX_cp_b2_event_owner` is a standalone owner for the existing
`VX_cp_event_unit`. It does not change or replace the shipped command
processor, register bank, ring, or resource arbiters.

Each client offers one stable `cmd_t` with `req_valid` until its
`req_ready` handshake. The owner latches the selected payload while the
event sink stalls and only accepts the client when the resource itself
accepts. Round-robin advances on that handshake. The same owner then
waits for the real event terminal pulse; selection, AW, and W are not
completions. On that pulse a one-bit completion is held for that client
until `rsp_ready`. That client cannot issue again while its result is
held, but other eligible clients can continue.

The legacy event unit takes a one-cycle grant:
`grant = event_valid && event_ready`. Use one exclusive owner, no bypass,
and a coordinated reset with the unit and its AXI adapter. The owner keeps
the unit busy until the unit's `done`; `event_ready` may stay high with
that exclusive contract. The legacy event unit raises `done` later, not
on grant. Reset cancels local work and results; it does not roll back an
already accepted memory side effect. The owner transports the legacy
terminal indication, not a new AXI success or error classification.

## Verify

From the source root, with pinned Verilator 5.050 and Yosys/Slang:

```sh
python3 hw/dv/cp_b2/test_cp_b2_event_owner.py --out-dir "$(mktemp -d)" \
  --verilator /path/to/verilator --yosys /path/to/yosys
```

The test builds fresh configured headers and the actual stock event
resource. Its modeled AXI partner checks distinct addresses, all write
lanes/strobes, hold across independent stalls, delayed real B
handshakes, one delivered result per eligible job, continued progress when
one client's result is held, and round-robin under sustained demand and a
both-eligible idle-gap case. The scoreboard also checks coordinated reset
and no ghost response. The owner alone is generically synthesized.

Verified scope is **two clients, normal EVENT_SIGNAL, and modeled AXI
only**. No doorbell/MMIO composition, EVENT_WAIT dependency policy,
64-queue or full command-processor/SoC integration, runtime capability,
bus error handling, or physical qualification follows from this test.
