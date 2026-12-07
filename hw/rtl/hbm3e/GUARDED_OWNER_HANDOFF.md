# Explicit handoff of one guarded HBM client

The optional owner mux lets two already existing foreground
requesters time-share one actual typed HBM guard client. Each
requester has its own local tag space. This is a local admission
boundary, not an instruction to drain the clients' upstream work,
the entire HBM controller, or any processor's cache.

## Owned request, response, and switch

An explicit tagged switch wins over admitting an additional request
on the same clock edge. The mux captures at most one already accepted
request at a time. Its complete original payload and owner remain
saved even if the guard is not ready. An offered guard request cannot
be withdrawn just because a switch is pending.

After the guard actually accepts the request, only its matching
typed operation and tag may retire that debt. The returned data and
status are held for the original owner. A normal memory error is
forwarded to that owner, not converted to a successful access.
A foreign result cannot settle the debt; protocol faults are
reported separately from ordinary errors.

A switch response becomes valid only when all three are clear: the
saved request offer, the guard's actual accepted debt, and the
original owner's unconsumed response. The new owner becomes active
only when the switch response itself is accepted. Both requesters
remain closed while that response is held. The same-target contract
can serve as an explicit local drain fence. This does not cancel,
flush or retire a request that was never accepted.

## Scope

The backend forwards ordinary READ and WRITE operations and
does not originate or schedule background maintenance. Clearing an
outstanding exchange on reset requires coordination with the real
guard and source endpoints; reused local tags are not an epoch or
replay guarantee. Only the mux boundary's actual old response
handshake matters: an enclosing AXI adapter may still hold its
separate host B response without keeping the mux in its old phase.
Other clients can keep using the unchanged guard.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-hbm3e-guard-owner-handoff W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guard-owner-handoff.json) records **3,672 checks
in 244 cycles** with three actual scalar AXI adapters, one real
shared guard and two modeled PHY lanes. It distinguishes the held
guarded WRITE, held original mux response, the held switch receipt,
and the separate held outer AXI B. A request from the new owner
with the same client tag and beat reads the actual previously
written backing. The independent peer completes while the old
write still waits for its modeled physical result. Reverse
handoff drains a real matched write error without probing the
failed location afterward. It does not separately exercise
same-owner fencing, a pre-guard escrow stall, or malformed replies.
