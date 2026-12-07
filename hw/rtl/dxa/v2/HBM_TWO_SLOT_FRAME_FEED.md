# Bounded DXA frame feed with two read slots

This optional producer feeds a contiguous byte frame from the
unchanged [two-slot HBM reader](HBM_TWO_SLOT_READ.md). It takes a
trusted, aligned, nonempty whole-beat window and checks the widened
frame end before issuing anything. Two real accepted requests can
be outstanding. Each greedily aligned fragment is 1, 2, 4 or 8
bytes; no logical fragment crosses the frame end. A real guard
fetches a whole beat, which remains inside the supplied aligned
window. An empty frame at a valid position, including the exclusive
end, succeeds without bytes, LAST or memory traffic.

A registered serializer holds the next byte until the consumer
accepts it. While the serializer stalls, genuinely free reader
slots can fetch later fragments. The actual acceptance order,
not media return latency, governs the output stream. On the
normal path LAST marks the last declared byte. An output offer
does not increase the reported progress.

A failed fragment blocks a new fragment and prevents failed or
younger data from reaching the output. Any older buffered clean
bytes may still transfer; accepted count and correction report
only that true prefix. Already admitted younger fragments still
owe their real terminal, even if the guard has not yet issued
their physical operation. The error result waits for those
debts and the older serializer to drain. A failed prefix never
asserts the frame's LAST; this does not undo delivered bytes or
establish publication to memory.

The fixed old reader is the sole private downstream and provides
the actual ready/busy relationship. Unexpected private tag or
payload shapes are diagnosed without manufacturing a result. The
trusted binder holds configuration and coordinates reset. It
does not change the stock DXA route, implement an external allocator,
or establish cache, rollback, total fairness, physical bandwidth
or hardware qualification.

## Reproduce

```sh
make wave16-dxa-v2-hbm-two-slot-frame-feed W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-hbm-two-slot-frame-feed.json) records **5,033 checks
in 376 cycles** across seven commands. It measured later read-ahead,
actual guard error and younger drain, a preserved eight-byte prefix,
a separate two-byte prefix with same-edge error veto, accepted
correction versus discarded correction, no-media empty/bounds cases,
and normal reuse of the same RTL instance without reset.
