# Optional mounted host upload and tensor source lease

The mounted upload service will protect one whole source beat and the
disjoint two-beat descriptor reservation on the existing modeled RS
fabric. It uses the original public AXI host clocks and bulk/scalar
interfaces. Other traffic remains independent. This phase verifies
only the complete host upload and loan interface. The subsequent stage
will attach the frozen tensor descriptor and real stock consumers;
there is no stock or tensor-execution result at this boundary.

A trusted arm selects one identity for the fixed source beat. Admission
depends on a real accepted bulk AW using the exact aligned address and
supported full-beat shape, a real matching all-byte guard WRITE with
successful returned operation/tag, and the original accepted host B.
These are three observations, not interchangeable permits. Local
zero-strobe OKAY and physical error cannot authorize a loan. Pending
host responses are not manufactured or dropped when the loan is armed.
An accepted downstream claim still needs explicit matching release.

Reservations cover full physical beats. A protected unrelated write
must not issue memory work; a legal read observes the actual fabric.
The contract is opt-in and scoped to real admitted writes in this
modeled service. No default/physical or global memory isolation claim
and no cache-coherence or reset-recovery claim.

## Configured modeled evidence

The [protected host upload](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-top.json) passed **15,631**
checks while mounted and three separate cases for zero-strobe,
matched physical write error, and a rejected first format. An older
same-ID B could not pay a later arm. The actual full lower WRITE and
original accepted AXI B were separate prerequisites for the later
loan. An independent bulk read completed while the WRITE was owed,
and a real scalar audit read the filled word while B stayed held.
Five protected client writes were denied without lower work. A
real loan, matching release and later newer arm accepted in order;
an overlapping maintenance offer remained blocked. This covers
the host upload and explicit loan boundary, not stock execution.

The zero-strobe case also held an actual pre-arm AW across a later
arm; the old write stayed denied. Its separately accepted new
zero-strobe B was local OKAY, with no lower write or credit.
The matched media-error case settled only its own failed WRITE and
later accepted B, without granting a loan. Wrong-first left all
mount-dependent inputs unaccepted and still recorded real REF on
all four modeled lanes. Generic Slang/Yosys reported zero structural
problems, not timing, performance, or physical qualification.

```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-u64-fill-top W16_VERILATOR=/path/to/verilator
```
