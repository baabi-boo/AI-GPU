# Opt-in banked guarded RS codeword path

This composition gives each of four modeled HBM pseudo-channels its
own byte-strobed beat guard and serialized RS codeword channel. The
existing router preserves request tags and maps a 26-bit physical
beat to lane bits [1:0] and a 24-bit local beat. Each selected guard
owns the usual READ, WRITE, and SCRUB ordering for one local beat.
A partial write preserves untouched bytes through read/merge/write;
a correcting scrub holds ordering until the matching rewrite
terminal. A corrected ordinary read does not request a rewrite.

The trusted media owner declares format 1 once per reset epoch.
Ingress opens only after that exact declaration matches every
codec's reported format. A wrong first accepted declaration closes the epoch
until coordinated reset. This is a configuration commitment, not
storage discovery, content authentication, or conversion. Supply
only media encoded for this format. The PHY still schedules
autonomous refresh while fresh client ingress is closed.

The four independent channel PHYs use the codeword-channel ABI:
576 bits per codeword and a matched eight-bit terminal token with
explicit read/write direction, scoped to one lane. It is not the
generation-token transport of the banked SECDED path. Keep exactly
one matching lane-local PHY completion for every accepted CAS and coordinate
reset with the media transport. No replay protection is added for
a wrapped token or across reset. The format uses two RS symbol
interleaves; the frozen correction logic handles one changed byte
in each interleave, not arbitrary multi-byte errors. A lane's sticky diagnostic is
observable but does not assert ownership of another lane's debt.
The fabric does not promise same-client tag ordering or that a new
offer bypasses that client's held request or selected response.

## Configured modeled evidence

The [four-lane guarded RS codeword path](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-banked-rs-codeword-top.json) passed **5,356 checks**.
It verified two full modeled repair writes, one corrected ordinary
read with no rewrite, and one known uncorrectable read. Four peer
requests retired, and the three peer lanes accepted refresh, while
a distinct lane-zero native request was held behind an unpaid
repair. A separate same-beat read stayed behind the real rewrite
terminal. A rejected format declaration kept data closed while
all four lane schedulers still refreshed.

```sh
make wave16-hbm3e-banked-guarded-rs-codeword-top W16_VERILATOR=/path/to/verilator
```

This is directed evidence for selected modeled transactions, not a
throughput, default path, physical HBM, or device Chipkill claim.
