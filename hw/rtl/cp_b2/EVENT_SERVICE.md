# Opt-in B2 command-processor event service

`VX_cp_b2_event_service` accepts typed `EVENT_WAIT` and `EVENT_SIGNAL`
commands from two clients. Each client has one slot until it accepts its
result. The service records independent results and permits the other
client to progress while one holds its result. It is not connected to
the default CP, the stock queue scheduler, or a host-visible aperture.

A command must address an eight-byte aligned event word. A signal emits
a single narrow AXI write to the addressed lane. AW and W are tracked
separately; only a matching B response after both have been accepted can
complete an attempt. A wait issues a single narrow AXI read. Only a
matching terminal OKAY read permits a comparison. A successful miss
charges one poll and yields to a pending peer before the waiting client
can retry; zero poll budget is rejected without issuing bus traffic.
The configured comparisons are unsigned EQ, NE, GE, and GT.

An attributed non-OKAY response reports a typed read or write error. A
wrong ID or nonterminal read during an owed response poisons the active
attempt but does not independently release it; a subsequent matching
terminal response resolves it as a protocol error. The sticky protocol
indicator and typed results are not a recovery or host notification
protocol. A missing terminal can stall progress. The service does not
provide timeouts, request epochs, reset recovery across an active bus, or
rollback of writes already observed by a target.

## Reproduce the scoped verification

From the out-of-tree B2 configuration:

```sh
make -j1 wave17-cp-event-service W16_VERILATOR=/path/to/verilator
```

The asserted test checks two independent slots, fair progress from a
miss to a peer signal and back to a successful wait, W before AW,
selected-lane masks, real matching R/B errors, exhausted and zero poll
budgets, and a true terminal following wrong-ID and nonterminal R beats.
The partner is a deterministic software AXI memory model. This does not
verify NE, all AW/W/B arrival permutations, host memory visibility,
stock integration, or hardware operation. The separately compiled causal
controls and generic synthesis check are recorded in the
[source-bound receipt](../../../docs/project/evidence/b2-wave-17/w17-cp-event-service.json).
