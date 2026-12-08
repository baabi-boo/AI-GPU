# Opt-in global span for the banked SECDED patrol

The banked patrol service exposes one finite command per local lane.
This wrapper adds one trusted contiguous physical byte span and
plans its exact striped projection. Width is deliberate: the
exclusive end may be 4 GiB, even though no valid address is that
exclusive byte. Align and validate the full range and attempt budget
before normalizing or taking lane residues.

Let the normalized start/end be S and E. Clip the planned end to
X = S + min(max_attempts, E − S) in widened arithmetic. The local
exclusive beat count at x on lane l is floor((x + 3 − l) / 4).
Launch only a nonempty local difference between S and X; retain the
exact target, actual command acceptance and actual receipt masks.
A global budget is a deterministic planned aperture prefix, not a
promise that all bytes before one global cursor were verified: a
lane failure or an out-of-order result can leave gaps. Per-lane
time and gap parameters do not establish wall-clock global policy.

Only genuine matching finite lane results grant their original
status, local cursor and attempted/clean/repaired counts. A failed
lane is not erased and another lane's real work is not cancelled.
An aggregate result holds all reported fields stable across host
backpressure. It is not a new global stop, pause, retry, rollback,
security boundary or default hardware route.

The useful directed boundary is [0xfffffec0, 0x1_0000_0000): the
five beats select lanes 3/0/1/2/3, all local exclusive ends become
0x40000000, and no end is sent as a real beat. A nonuniform high
prefix can prove that a lane outside the actual budget never gets
a command. A separate real media failure with another lane's repair
still owed should not permit early aggregate completion. These are
modeled verification goals, not already observed results.
