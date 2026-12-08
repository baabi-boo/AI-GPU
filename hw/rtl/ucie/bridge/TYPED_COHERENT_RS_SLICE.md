# Optional local coherent slices with typed storage outcomes

This profile connects two local coherent request/response slices to the
typed storage backend and modeled banked RS memory. It does not join the
default coherent mesh, implement snoops or recalls, or qualify physical
memory. Coherent requests are lower-sector only; the paired cache and its
backing still use the existing opt-in modeled profile.

## Directory authority and progress

Each slice retains actual stock request ordering, snoop filter, directory
storage, sharer tracking and perf observations. The optional profile admits
one public transaction per slice at a time, through acceptance of its
held response and registered order retirement. Only the real directory can
authorize a PUTM. A wire asserted by a verification driver in the separate
isolated lane test is not evidence of directory authorization.

Cold GETS establishes shared state without assigning an exclusive owner.
A clean shared hit can return the existing stock SRAM bytes. GETM grants
Modified only with compatible clean ownership conditions. A read requiring
recall of E, M or O ownership is refused even when its requester was the
current owner. This profile also refuses dirty resident read hits rather
than granting from dirty data without a verified recall/victim update
protocol. A lawful resident PUTM can leave dirty data in the SRAM and
release the original directory owner; retrying that same read need not
drain it. A local refusal need not suppress replacement-age bookkeeping
done by the genuine stock lookup.

A positive storage result distinguishes READ_HIT, READ_FILLED, resident
dirty store and a committed direct backing WRITE. In particular, a
READ_FILLED already paid its real backing READ and wrote the cache row;
there is no legacy second fill. A correct-owner PUTM miss can issue one
direct full-strobe modeled WRITE after the child miss is consumed and the
same typed owner is idle. A posted request alone never authorizes final
owner release or WB_ACK.

## Failures, holds and scope

After a real typed failure, the profile restores the exact prior directory
authority on a valid original row, or invalidates the exact new transient
way if there was no original row. No success, data grant, physical
persistence, rollback, automatic recovery or new ECC diagnosis is implied.
A held public result preserves identity and canonical body. Its genuine
acceptance, not an offered response or an unrelated same-number ID, earns
the live order retirement.

The optional flow derives two named RTL modules from exact frozen stock
FSM/slice inputs using reversible edits, without modifying the original
files or inflating production LOC with generated copies. The no-snoop
scope, externally backed strict typed statuses, single live local
transaction and fixed cache replacement preference are explicit limits,
not claims of production GPU coherence or performance.

## Measured acceptance

The [optional local typed coherent slices](../../../../docs/project/evidence/b2-wave-16/w16-p2-typed-coherent-rs-slice.json)
passed **34,760** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-slice`. Directed slice 0 traffic exercised
the real directory and order table, stock cache rows and modeled banked RS
memory. In the clean run, a rightful owner completed a direct WRITE after
a cache miss. In a separate run, a matching modeled WRITE error restored
the original Modified authority. A modeled READ failure invalidated the actual newly allocated
directory way without installing data. None of these checks qualifies
default routing, snoops, dirty reacquisition, the mesh, or physical HBM.
