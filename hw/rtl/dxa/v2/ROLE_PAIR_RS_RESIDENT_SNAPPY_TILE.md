# Selected resident protected source for the existing stock pair

This opt-in modeled composition leaves one serial AXI writer and one stock
role pair in place. It selects one of two independently prepared 128-byte
source allocations. The unselected slot is not a second stock job and
its presence does not establish fairness.

## Two independent lifetimes

A request identifies a slot, its full source lease epoch, a separate
monotonic stock group epoch, and two monotonic role sequences. A private
reservation freezes the selected scope before the first stock offer. It
is not acceptance: the original qualified loan and actual stock bind
still need to happen on the same edge. The complete trusted job must
stay stable from reservation through that edge. The binder escrows an
exposed job when its own offer stalls. A source epoch does not have to
increase across two different source slots.

The selected source and metadata ranges cannot change with a later
public slot input. The stock pair can publish a full metadata WRITE and
read it back only in the selected metadata aperture. Payload READs must
be in the two selected source beats. A fault does not suppress an owed
guard response. The stock result, per-member drains, real retirement,
observed tile idle, checked source release, and later lender/binder idle
are distinct conditions. A success response alone is not a release.
Selecting the peer does not replace observing the old lender's idle.

If a matching stock upper READ reports a modeled media error, the
prior 128-byte upload is still acknowledged. A selected transport fault
may quarantine the exact old selected source, not the peer. The
unselected source may remain prepared even while the only stock route
is parked. This does not establish a new launch after failure without
a separately verified recovery path.

This is pre-silicon only. No default/coherent route, simultaneous
accepted AXI addresses or stock groups, general dynamic configuration,
physical HBM qualification or rollback is claimed.

## Modeled verification

The [selected resident-source path](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-snappy-tile.json) passed **217,659**
checks across three modeled runs. In the **155,641**-check mounted
run, one serial AXI writer prepared A and B before the existing stock pair
selected B, then A. Two increasing stock group epochs remained distinct
from the decreasing source lease epochs. Each job read ten guarded slices
from two source beats, decoded 72 bytes, and committed all 72 bytes to
each of its two selected consumers. Four real architectural loads checked
distinct words across the two jobs, not full memory readback. Each job
drained and retired before the matching checked source release. A was
submitted after B's scope cleared; its actual loan then waited behind
an older I/D/DCR exchange.

In the **59,729**-check upper-B media-error run, five lower
reads paid cleanly before the accepted typed error from the matching first
upper physical READ. The decoder reached 37 bytes, but only 32 bytes per
selected consumer actually committed. Both members reported failure and
drained. B's already acknowledged 128-byte upload remained paid. Its
stock route parked without retirement or source release. A stayed prepared
and no alternate A stock job was attempted in this failure case. The cold
run passed **2,289** checks: it accepted the wrong first declaration
as a declaration, not an open mount, accepted no data or stock demand, and
refreshed all four modeled lanes. Separately, the selector unit passed 232
checks over ten boundary cases; those are not mounted stock checks.


```sh
make wave16-dxa-rv64-guarded-role-pair-rs-resident-snappy-tile W16_VERILATOR=/path/to/verilator
```
