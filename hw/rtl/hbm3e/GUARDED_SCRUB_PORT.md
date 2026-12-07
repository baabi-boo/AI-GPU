# One-use foreground HBM scrub permits

This opt-in port does not walk memory or issue maintenance automatically.
A trusted binder may install or revoke one permit for one normalized
physical beat. Permit installation only changes the admitting port.
An explicit accepted command must supply an aligned physical-byte
address whose entire beat is representable and must match the permit's
ticket and exact physical beat. A successful local admission consumes
the permit once. This protects this port, not unrelated guard clients.

The only downstream operation is scrub (opcode 2). On eligible
admission the owned request is held until the unchanged shared SECDED
guard accepts it. The guard reads the beat and rewrites only a successful
correctable case, in one reserved or ordered same-beat transaction.
Uncorrectable contents and transport/write errors are all exposed as
generic media errors; this port cannot partition those errors by cause.
A credited corrected result means the modeled true repair write
completed, not that external memory persisted or that unrelated traffic
was ordered.

## Two ordering lifetimes

A real matched final native response releases the guard's same-beat
dependency. An ordinary access to that beat can proceed even if the
scrub caller is still holding its receipt. But until that exact receipt
is accepted, the guard retains its single outstanding scrub-capacity
slot: another scrub is not admitted. These are two different events.
The port does not pretend a held result orders unrelated ordinary traffic.

No background range scan, fixed refresh policy, global exclusive
allocation, stock/coherent integration, replay security, FPGA
measurement, silicon measurement, repair rollback or physical
qualification is established by this opt-in local port.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-hbm3e-guarded-scrub-port W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-port.json) records **2,265 checks
in 192 cycles** with two real permit ports and two actual full-width
AXI reads through the unchanged shared guard. The modeled physical
backing stores the repaired codeword only at its real acknowledged
write, then the AXI peer reads those repaired data. The receipt does not
claim that a failed write did not affect hardware, or that an
independent client cannot write this address.
