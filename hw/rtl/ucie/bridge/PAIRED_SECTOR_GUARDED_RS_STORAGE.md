# Optional paired-sector storage backed by guarded RS memory

This boundary connects the existing paired-sector cache, a typed backing
owner, and the existing banked RS backing. It is a storage transaction
profile for a future coherent client. It is not wired into the default
P2 GPU path or the coherent directory/NoC, and does not qualify physical HBM.

## Command and completion

Each of two independent slices has one live command. It accepts an aligned
64-byte READ or a full-sector WRITE_HIT. A write to a nonresident line or
sector returns a typed miss and does not create a fill. A command outside the
fixed home slice, partition, or full-beat window returns a local error
without accessing the paired SRAM or backing. Slice 0 uses partition 1 and
[0x2000, 0x2840); slice 1 uses partition 6 and [0xffffff00, 0x100000000).
The end is exclusive and checks all address bits; a window need not contain
both sectors of its last line.

A cold READ first looks up the actual paired cache. On miss the endpoint
pays a matching READ record from the typed owner before issuing an install
to the cache. The success result appears only after accepted install and
the real stock bank acknowledges the new row. The returned filled payload
is the accepted media word; a later warm hit reads the stored bank row.
A matching media READ error returns no data and issues no install.

If a dirty row must be evicted, the cache offers the original victim
address, original partition, full strobes and data. The active replacement
command identifies the serialized WRITE. An accepted request is not
completion. The same-index owner emits a separate typed WRITE receipt
after its backed terminal. Only a matching successful receipt advances
dirty debt, and the new row is installed only after all debts are paid.
A matching WRITE error keeps the old local rows and dirty metadata, and
the slice stops admitting new commands. It does not roll back an earlier
successful modeled WRITE. Controlled reset and recovery are not defined
here; identical stale replays after complete identity reuse are not
distinguishable.

## Frozen legacy path

The existing lower-only owner and all legacy named runs retain their exact
files. The new owner is generated as a distinct module from the pinned,
unchanged source via two reversible substitutions: its unique declaration
and its low-six-bit alignment check. Its 48-bit request/echo, range,
partition, home hash, typed statuses and hold semantics remain unchanged.
The underlying RS backing already addresses real 64-byte beats in the
modeled lanes. No maintenance RUN, cache scrub port, full MOESI behavior,
or physical timing claim is added.

## Verification receipt

The [optional paired-sector storage profile](../../../../docs/project/evidence/b2-wave-16/w16-p2-paired-sector-guarded-rs-storage.json) passed **21,766**
checks in each of two fresh builds, including the configured
`make wave16-p2-paired-sector-guarded-rs-storage` target. It couples distinct
stock cache rows to the banked modeled RS backing. An actual upper-sector
victim paid one full-strobe modeled write before replacement. Later separate
modeled reads returned the changed upper word and unchanged lower word. A matching
modeled upper read error did not install a row, and an independent upper
request on the other slice completed while the first read was held. A
separate second-write failure kept both old dirty cache rows, without
undoing the first modeled write. This is not default or upper-sector
coherent SoC support, cache recovery, or a physical memory result.
