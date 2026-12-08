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

The directed verification is designed to distinguish an actual stalled lane-0
native offer from an older guard-owned beat, and observe independent
peer demand and refresh progress. It is designed to check real modeled write
commit, independent RS representation and a known uncorrectable
case. No default, physical HBM/device qualification, measured
PPA, or Chipkill guarantee changes.
