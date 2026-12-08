# Optional disjoint clean P2 home windows

This opt-in profile connects both fixed sector policies to the same
real two-node, single-die coherence mesh, paired SRAM and modeled
guarded RS backing. The older upper-only profile remains separate.

| Physical home | Qualified sector | Trusted partition | Demonstration window |
| --- | --- | --- | --- |
| 0 | Lower 64 B (mask 01) | 1 | [0x2000, 0x2100) |
| 1 | Upper 64 B (mask 10) | 6 | [0xffffff00, 0x1_0000_0000) |

The directory still keys permissions by whole 128-byte lines. Both bounds
are 128-byte aligned; windows are nonempty, in one page each, at or
below the exclusive 4 GiB ceiling, and do not overlap. The existing
die-zero physical hash must also select the specified home. A legal
pair geometry does not guarantee that every contained beat hashes to
that home. Trust does not depend on whether the same numeric
partition value could be configured for another window.

An otherwise in-range wrong half is locally rejected before new
NoC or directory debt. Actual accepted requests retain their complete
address, physical route, partition and numeric transaction identity,
with a widened 49-bit exclusive-range check. Same-line ordering holds
through true public acceptance. The separate policy leaf exercises
request geometry and shapes only. The mounted responses travel
through the real mesh and typed slices.

GETS can use the real paired SRAM or issue a modeled backing read.
PUTS authorizes only the current clean sharer, applies the actual
same-way directory update, and returns WB_ACK only after that update
pays. Another clean reader or the other home's progress is not
removed. The last sharer invalidates that permission without erasing
the stored data, so a later GETS can allocate permission from warm SRAM.
A well-formed vacant PUTS can still do a real ordered lookup; its
semantic NACK requests no permission update or storage operation.

The profile's single static format gate blocks both external READY and
real downstream VALID on invalid window geometry. It does not suppress
autonomous modeled refresh, nor cancel any previously owed response
in a valid profile. An ordinary matched modeled READ error is a
separate outcome from invalid window geometry and from injected
directory/SRAM ECC.

This is not a change to default routing, multi-die, dirty ownership,
writeback, physical media, or timing/performance. In particular it is
not mixed-half coherence under one 128-byte directory key or measured
hardware qualification.

## Reproduce

Configure the exact checkout out of tree for `aigpu-b2-tile` and run
`make wave16-p2-disjoint-clean-guarded-rs-soc`. The runner first executes
the three normal cases in a fresh assertion-enabled build. It then
verifies and retains that build's archive before independently building
and running the overlapping-window fixture. The latter varies only the
board's compile-time window pair, not the positive profile or original
P130 target.

The separately compiled policy fixture is
`hw/dv/noc_coherence/sim/tb_p2_disjoint_clean_home_policy.sv`, with
its same-base-name C++ driver. Build it as the top with assertions and
the checked-in NoC, L2 MOESI, and disjoint policy packages in that order.
It drives explicit bounded input combinations over all request operation
encodings, homes, masks and partition values. Its allowed-vector
counter is not a transport acceptance or a memory-work counter.
