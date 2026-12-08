# Optional independent clean reads and posted writes on one guarded array

This top instantiates one unchanged frozen-cache clean reader, one
unchanged posted-write owner, and the same mounted four-lane guarded RS
array. The reader uses its own typed slot and admission/return signals.
The posted writer uses a separate typed slot and strictly separate held
audit. An equal numeric transaction ID does not make the two operations
one owner.

The two configured windows are disjoint, with fixed bounds. The reader
keeps the prior clean lower-sector and unique-set restriction; the writer
keeps its whole-beat trusted write restriction. A write on this endpoint
cannot target the reader's window. Immutability of the cache-visible image
is a trusted platform contract and is not enforced against unrelated
external writes. Each endpoint sees the common mount and matching static
window configuration, but only its own slot park signal. A held audit or
writer fault does not consume a reader result or pay its backing debt.
The existing guarded per-lane arbitration is unchanged. This top adds
no shared busy gate, no legacy mixed-route arbiter, and no route from a
posted write receipt to the legacy read-fill port.

The proof is about independent configured clients, not coherent cached
copies of a writable region, global isolation, a production default
route, dirty writeback, cache invalidation, replay/reset recovery,
physical memory or measured bandwidth. Trusted background maintenance
remains a separate existing interface and is not a third application
owner in this checkpoint.

## Configured modeled evidence

The [joint clean-read and posted-write path](../../../docs/project/evidence/b2-wave-16/w16-l2-p2-clean-read-posted-write-top.json)
passed **5,412** mounted checks. A low-window write remained
owed while a lower-sector read in the disjoint high window used the same
local ID and completed an actual frozen cache fill. A later read with a new
ID hit that cache without a second backing READ. After the real write
return, its held audit did not block a second high-window lower-sector
cache miss. The separate write-error case passed **5,684**
checks: the actual matching modeled error parked only the writer. Cold
and warm cache reads finished during the held failed audit, and another
cache miss paid after the audit while a new posted write was denied.
The rejected-first format passed **1,129** checks with no new
owner, no physical data operation, and refresh on all four modeled lanes.
The result covers the selected disjoint stripes and independent
endpoints, not writable cache aliases, legacy mixed routing, or hardware.

Generic structural elaboration reported zero problems in the configured joint model. The existing default routes remain unchanged; no systemwide visibility is implied.

```sh
make wave16-l2-p2-clean-read-posted-write-top W16_VERILATOR=/path/to/verilator
```
