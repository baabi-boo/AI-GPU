# Optional striped span over the banked RS patrol service

The RS path uses the existing span planner and receipt checks from the
SECDED path with the existing four-lane RS patrol service. The production
projection verifies the exact source it extends before generating the
opt-in module. Its local patrol commands and results remain the existing
real lane interfaces. No old SECDED or RS route changes.

A trusted storage-format declaration must be accepted and registered
before the parent can book a new global span. A caller's held span,
including one that would be invalid after mounting, is not accepted
while format is closed. A wrong first declaration cannot turn a held
offer into an accepted command or fabricate either an invalid-span or
a successful completion. Lane refresh remains independent of the
format gate.

The half-open aligned global span may end at the exclusive 4 GiB
boundary. The planner validates the widened endpoints and clips the
requested span to its maximum-attempt aperture before splitting it
over the four stripes. It launches only nonempty selected lane ranges
and holds original completion fields until their public acceptance.
The aggregate records individual lane results; it is not a claim that
all addresses below one global cursor were successfully checked.

A failed lane's report does not retire a peer's outstanding correction
write. Error tracking preserves real accepted tags, counts, directions,
and lanes. This is an opt-in modeled RS path; no default route, physical
Chipkill, reset recovery, coherent cache contract, or mapped timing is
qualified.

## Configured modeled evidence

The [four-lane RS span service](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-span-service.json) passed **5,691**
checks after mounting and **1,022** with a rejected first
format. The mounted test covered the last five beats below 4 GiB
without wrapping and a capped span that dispatched only two lanes.
A lane reported an uncorrectable error, but the group waited for a
peer's genuine repair write to finish. The rejected format accepted
no span or demand operation while all four lanes refreshed.

```sh
make wave16-hbm3e-banked-guarded-rs-span-service W16_VERILATOR=/path/to/verilator
```

The mounted model produced four typed span outcomes, including
an invalid-span result with no demand. The cold wrong-format model
held a malformed input without accepting it or manufacturing that
result. Generic Slang/Yosys reported zero structural problems, not
mapped area, timing, or physical qualification.
