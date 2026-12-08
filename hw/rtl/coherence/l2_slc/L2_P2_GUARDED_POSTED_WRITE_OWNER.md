# Optional posted-write ownership on the guarded RS array

The original frozen depth-two WB FIFO has a one-way request drain. Its
counter measures dequeue, not a memory acknowledgment. A separate owner
retains an accepted posted record until a matching typed return through
the mounted P97 memory path and a separately held audit acceptance.
This write receipt never enters a read-fill consumer.

A new record is captured only at its original READY/VALID edge. The
owner retains ID, complete byte address, partition, data and mask under
lower backpressure. Whole-beat bounds are checked before projection.
An inadmissible accepted write has a distinctly labeled local rejection
with no lower request. A foreign or malformed return is not payment.
This is a dedicated write slot, not a new mixed legacy traffic policy.

A clean matched nonzero write receives its own held audit. A zero mask
first reaches a real guarded no-op terminal and initiates no physical
write. A matched media error has a held failed audit and parks admission.
No already visible valid output is withdrawn. There is no rollback,
retry, snoop handoff, recovery protocol or default route change.

The isolated frozen FIFO is exercised as a real producer, not as a
dirty coherent cache route. This does not demonstrate dirty-coherent
visibility, arbitrary partition isolation, or physical HBM.

## Configured modeled evidence

The [posted-write owner on guarded memory](../../../../docs/project/evidence/b2-wave-16/w16-l2-p2-guarded-posted-write-owner-top.json) passed
**4,823** mounted checks. The original depth-two FIFO accepted
four writes and dequeued three into the new owner; dequeue did not mean
memory committed them. A separate read completed while the first write
owed a real return. The first write's held audit blocked the second
dequeue; only its actual acceptance allowed the real full-FIFO pop and
push. Two matching writes committed in the model. The third got its own
true write error and held failed audit, leaving the fourth record in the
old FIFO. The separate typed-producer case passed **2,392**
checks for real partial read-modify-write, a matched zero-mask no-op
without physical data work, and a local address rejection. The
rejected-first format passed **1,252** checks: the old FIFO
could fill, but the new owner accepted nothing, no data went to memory,
and all four modeled lanes refreshed. This does not qualify dirty-cache
coherence, legacy mixed routing or physical HBM.

Generic structural elaboration reported zero problems for this configured modeled write-owner path. The legacy cache path remains unchanged and this model does not establish systemwide visibility.

```sh
make wave16-l2-p2-guarded-posted-write-owner-top W16_VERILATOR=/path/to/verilator
```
