# Guarded FP32 feedback between two MXFP4 reductions

The optional feedback owner sequences two real reductions of one
N=16, K=64 job. K0 uses positive-zero C seeds. Its selected FP32
outputs go through the existing typed result store. K1 receives
only selected 32-bit values read back from the active result beat
through a dedicated guarded READ. Old arithmetic flags are not
stored in that record and are not restored as part of C.

## Ownership and isolation boundary

The trusted binder provides one active B lease and reserves the
entire A, B, and result address ranges. The owner checks the fixed
A record and result beat against the declared B arena with widened
exclusive-end arithmetic, and rejects a plan whose second mask
is not a nonempty subset of the first. A valid command uses two
different reduce tags and one captured tile and result address.
This does not allocate global memory or police another client.

The first real reducer and result-store admissions occur together.
A first store result must match the owned job, reduction, tile,
mask, K span, destination, and successful completion fields.
A genuine matched store acknowledgment alone qualifies the
dedicated C read; a store offer or an error does not. The owned
READ must in turn return successfully before K1 is offered. An
unmatched result is diagnostic and cannot settle a debt. Selected
C bits are held stable up to the second actual admission; other
C lanes remain zero.

The second store result is checked independently. The held outer
receipt indicates which store acknowledgments really completed.
A first write failure or necessary read failure can prevent K1
entirely. Failure does not imply rollback, a guaranteed unmodified
beat, or protection against tag replay across reset or wrap.
The binder must keep its actual reader, reducer and store leases
until the matching joined release.

## Verification boundary

A modeled PHY can validate real request ownership, read-back
bytes, and both arithmetic passes. That does not establish
physical persistence, cache coherence, timing, stock routing,
or a broad numeric-mode sweep.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-mxfp4-guarded-c-feedback W16_VERILATOR=/path/to/verilator
```

The [source-bound evidence](../../../../docs/project/evidence/b2-wave-16/w16-mxfp4-guarded-c-feedback.json) records **29,611
checks in 3,395 cycles**, with 20 arithmetic groups in the successful
two-pass chain and 44 groups across all live cases. The second pass
uses the actual stored FP32 6.0 and returns 2.0 instead of the zero-C
counterfactual of -4.0. It also retains the stored subnormal value
without restoring first-pass underflow/inexact flags. The archived
model checks the entire merged result beat and the selected masks.
A rejected mask, a true matched first write failure, and a true C
read error do not launch K1. The fixture preprovisions A and does
not exercise a second-store failure or inspect a failed WRITE's
destination afterward.
