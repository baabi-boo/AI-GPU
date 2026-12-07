# Opt-in guarded source for an MXFP4 A tile

The existing single-column K32 reducer requests an A block using a tagged
pull. The guarded source services that request with one ordinary memory
read. A trusted shared lease launch supplies the job identity, logical K,
and base of immutable A storage. No stock kernel, host allocator, or A
writer is provided by this module.

A record is 32 bytes and is aligned to 32 bytes. Bytes 0–15 contain the
packed E2M1 lanes in low-nibble-first order; byte 16 is the opaque raw scale;
bytes 17–31 must be zero. For absolute K32 block `k`, the source checks
the configured range, computes `A_base + 32*k` without narrowing first and
requests one aligned 64-byte guarded beat. The saved address bit selects the
lower or upper record. A failed transport or malformed record does not
expose any partial operand.

A genuine accepted A pull owns one operation until its reply is accepted.
Its complete job, reduction tag and block index are echoed independently
of the guard's local READ token. The physical model receives a real guard
request and returns a token; the client port has no address on its response.
Only a matching accepted-operation reply can retire the outstanding
read. Foreign messages are diagnosed without inventing a response or
crediting unowned data. Reset is coordinated with the peer; no same-token
replay or timeout recovery is certified.

A successful result contains one packed tile and its scale. The error bit
on the committed matching result is understood by the unchanged reducer.
The guard's corrected indication is a separate A-source diagnostic;
it is not substituted for the existing B-side correction field or numeric
flags. Release waits until the actual composed path is idle.

The directed test uses the actual native guard and dual-channel modeled
PHY, the unchanged publication/B reader and K32 arithmetic. It preloads
ordinary A records at disjoint known addresses. A real A read failure at
K2 terminates the reduction after the already accepted K1
result, without issuing a K2 B tile or requesting K3. This does not certify
physical memory, a default kernel, stock local-memory arbitration, or a
general A-layout format.


## Reproduce

From a configured out-of-tree build with pinned Verilator 5.050:

```sh
make wave16-af4s-mxfp4-k-tile-reduce-guarded-a W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../../docs/project/evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce-guarded-a.json)
covers the correct upper/lower records, a true A-only ECC correction,
a genuine matched K2 read error and valid-ECC nonzero padding. The
failed K2 credits K1 only; no B K2 or A K3 starts. The padding failure
reports an A error despite successful guard transport and runs no B or
arithmetic. Early/foreign guard echo handling is assertion/static scope.
Two compiled controls separately reject a wrong selected half and
admission of the nonzero padding sentinel.
