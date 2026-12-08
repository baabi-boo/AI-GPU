# Demand-read reuse for an immutable protected resident source

The opt-in stock composition inserts a two-line buffer only at c6.
The original protected upload, metadata and stock engines and their
logical contracts remain unchanged; the extra boundary changes timing. The buffer opens on the original
joint stock bind and closes at the original checked scope clear after
release. Its authority is tied to the selected slot, full source lease
epoch, full stock group epoch, and exact two aligned source beats.

A fresh logical demand can use the appropriate already acquired line,
or it can create one real outstanding guarded READ. It never prefetches.
The exact matched real reply stays owed until retirement. Only a clean,
uncorrected matched full-beat reply can populate a line. Corrected data
and the typed correction indication pass through without allocating.
A matching typed error is forwarded without filling and blocks new
demands into that same failed scope. A valid offered response remains
stable under an external stall. A bad response of the wrong direction
or tag does not replace the real outstanding reply. Reusing the same
addresses in a new exact scope does not authorize an old line.

The stored bytes are a snapshot already acquired in a directly
protected, immutable interval. A later hit is not a new ECC observation
and cannot detect new media changes after that acquisition. This is not
a global cache, a coherent memory claim, a recovery path, a default stock
route, or measured hardware latency/throughput. A corrected event is
modeled and passed through, not a claim about vendor ECC coverage.

## Modeled verification

The [protected source reuse path](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-buffered-snappy-tile.json) passed **319,648**
checks across four modeled cases. In the **126,848**-check clean
case, both original source uploads preceded the two sequential stock
jobs. The twenty original payload reads still returned. Sixteen were
served from earlier clean snapshots, so the modeled payload path issued
four physical READs instead of twenty in the previous unbuffered fixture.
The four metadata reads remained physical and unchanged. Each selected
consumer received all 72 useful bytes per job. Actual architectural loads,
member drains, group retirement and checked source releases remained in
the trace. This is a transaction count for this tested scope, not measured
throughput or a new media observation for each hit.

In the **136,660**-check corrected case, the first B lower
physical READ returned a modeled RS1 codeword with one bit flipped
in one symbol; resident backing stayed clean. The original typed corrected result
passed through without filling the buffer. The
next original lower demand incurred a distinct real READ, held for
eight modeled cycles. Only its clean return filled that line. The two
groups consumed the same useful bytes and released as in the clean case.

In the **53,619**-check upper-B error case, four of the six
logical B returns were earlier lower-line hits. One genuine clean lower
READ and one genuine matching upper READ media error paid. The decoder
reached 37 bytes, but exactly 32 bytes per selected consumer committed.
B stayed parked without successful retirement or release, and A remained
prepared without a new stock submission. The cold case passed
**2,521** checks: the wrong first declaration was accepted as
a declaration, no data or stock demand was accepted, and all four modeled
lanes refreshed. Separately, the buffer unit passed 327 interface checks;
it is not part of the mounted result.


```sh
make wave16-dxa-rv64-guarded-role-pair-rs-resident-buffered-snappy-tile W16_VERILATOR=/path/to/verilator
```
