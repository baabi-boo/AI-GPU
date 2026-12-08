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

Directed native evidence is pending.
