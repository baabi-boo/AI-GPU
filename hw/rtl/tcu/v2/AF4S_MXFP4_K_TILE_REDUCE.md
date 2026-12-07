# Opt-in AF4S multi-K32 reduction

This reducer holds one execution lease and walks a checked consecutive range
of K32 blocks for one selected N tile and column. The lease's job and shape
come from the real shared AF4S publisher/reader launch, not from a second
caller tag. Admission is gated by an acquired, successful reader lease.
The K range is nonempty and the full-width exclusive end is checked against
the published K block count before issuing a request.

The A endpoint is a tagged pull interface. A request for a K block waits
for real source acceptance and creates one debt for that exact job, run and
K. The matching A tile and raw scale enter the single existing bridge only
on the real shared handshake. The reducer has no extra A/B tile buffer.
After the child accepts a matching B reply, its compact prefetch and real
eight-lane FEDP compute four rounded FP32 updates. The reducer adopts that
accepted FP32 result as the next K seed, ORs arithmetic flags, and keeps
reader correction separate. It does not request the next A tile until the
current bridge terminal has actually returned successfully.

A true B failure propagates the unchanged bridge status 1 through 7.
Invalid range, A-source failure and protocol failure use distinct local status
values. An unrelated A echo while there is owed A debt cannot discharge it.
The actual matching A response must still be accepted before retiring a
poisoned run. Late stray responses diagnose only; they do not mutate a held
terminal. On failure the terminal identifies the failed position and
credits only earlier accepted K successes, without returning a partial
numeric result, arithmetic flags or a correction bit. No subsequent A or
B request is issued for the failed run.

The original lease remains held from admission through consumption of the
final response, including between K tiles. Actual release has priority
over admission while idle; there is no same-edge refill after terminal
consumption. Common reset is coordinated with the source and reader; this
does not establish replay or timeout recovery.

The directed valid fixture uses three actual K32 blocks at fixed N tile
and column. It has a known serial FP32 final result of -8 with inexact;
single rounding of the same exact terms would give -4. The fixture
uses the actual host AF4S encoding for B, while A is independently supplied
through the tagged model. The DRAM interface is modeled; this is not an
eight-column GEMM scheduler, a stock kernel, or physical qualification.


## Run the directed verification

```sh
make wave16-af4s-mxfp4-k-tile-reduce W16_VERILATOR=/path/to/verilator
```

Use a configured out-of-tree build with pinned Verilator 5.050. The
[source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce.json)
records six outcomes: bad range, a matching A-source error, a wrong-tag
A reply while a genuine one is owed, an early reply before request
acceptance, a real K2 modeled PHY error, and a clean three-tile retry.
The K2 failure credits exactly one earlier success and never offers K3.
Two causal controls reject stale cross-K C and continuing after a child
error. The bench drives early and wrong-tag A replies; coincident
run-admission and unowned late drain are assertion/static scope, not
independently directed stimuli.
