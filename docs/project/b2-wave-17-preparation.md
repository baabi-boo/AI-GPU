# Wave 17 preparation: command-processor event ownership

This checkpoint verifies one optional ownership module. **Wave 16 remains
`in_progress`, and Wave 17 remains `not_started`** in the
[program ledger](b2_program_ledger.json). The default GPU and stock command
processor do not instantiate this module.

## What was verified

[`VX_cp_b2_event_owner`](../../hw/rtl/cp_b2/VX_cp_b2_event_owner.sv) associates
each accepted command with its requesting client until the shared event
resource really completes. An offer remains stable until acceptance.
The stock event unit sees one grant per accepted offer, and its terminal
`done` produces only the owning client's result. A held result prevents
that client from reissuing but does not block another eligible client.
This requires exclusive ownership of the resource and coordinated reset.

The [scoreboard and scope](../../hw/dv/cp_b2/README.md) use two clients,
the unchanged stock event unit, ordinary `EVENT_SIGNAL` operations and a
modeled AXI write partner with normal OKAY responses. In **10,029 checks**,
76 events were accepted and 76 writes saw both address and data handshakes,
75 AXI write responses and 75 stock terminal pulses occurred, and 74 results
were delivered to clients. Coordinated reset canceled one active event
before its acknowledgment and one completed, unconsumed client result.
Reset does not roll back a memory side effect. The bench separately
stalls offers, AXI responses and client results; it verifies per-client
association and round-robin order under the directed contention cases.

## Reproduce

From an out-of-tree configured build, with the pinned Verilator 5.050
and slang-enabled Yosys:

```sh
make wave17-cp-event-owner W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The target retains fresh evidence under `W17_CP_EVENT_OWNER_OUT`. It
compiles the real stock event unit with strict lint and active RTL
assertions; generic mapped synthesis and `check -assert` cover only the
owner and its arbiter. The [source-bound evidence](evidence/b2-wave-17/w17-cp-event-owner.json)
binds the stock and new inputs, generated profile headers and actual compiler
dependencies. This is not the whole-wave SoC simulation or a formal proof.

## Still open

No stock doorbell, MMIO, rings, fetch, command retirement, or completion
writer is connected here. A later two-ring test should exercise that
existing path and observe the terminal memory response before making
integration or visibility claims. This checkpoint excludes `EVENT_WAIT`
liveness, AXI error/status propagation, 64-queue operation, persistent CTA
dispatch, runtime changes, MIG, PCIe/IOMMU, coherent SoC integration,
and FPGA, silicon or physical qualification.
