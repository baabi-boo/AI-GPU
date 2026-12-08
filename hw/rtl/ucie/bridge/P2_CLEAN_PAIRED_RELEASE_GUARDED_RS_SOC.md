# Optional P2 atomic clean paired release

The optional two-home clean P2 model can release both halves of one
128-byte line with one clean PUTS. The request uses mask `11` and the
original whole-line-aligned address. The trusted home must contain the
whole line. The core cannot use mask `11` to GETS or authorize data
traffic. The default P2 routes and the older P133 and P134 targets
remain unchanged.

The directory checks the set's ways and selects one shared permission
row. The same requester must already be a reader of both halves in
that row, in the addressed home
and partition. The policy derives one proposed change using the
existing single-half rules, retaining the original row if either
half denies the request. A permission for only one half is not enough.
The proposal preserves any other reader and clears the row to its
canonical zero only when no readers are left.

A successful paired PUTS uses one directory SRAM write in the RTL model
and one same-way checked reread before the coordinator can offer a writeback
acknowledgment. The acknowledgment preserves the original mask and
identity; no data, dirty ownership, storage request, or backing-memory
write is part of the operation. A denied partial claimant receives a
clean NACK without affecting either half. A successful offer held by
requester backpressure remains immutable, and the same-line fence
persists through true public response payment. The no-mutation guarantee
describes denial before commit. If a real write occurs but its reread
cannot be verified, the operation does not earn a successful response;
this profile does not promise rollback.

The pure policy checks are separate from the mounted model. Neither is
physical memory qualification, a measured hardware result, or evidence
of support for dirty, snoop, or general recovery traffic.

## Reproduce

Configure the exact repository out of tree for `aigpu-b2-tile` and run
`make wave16-p2-clean-paired-release-guarded-rs-soc`. This named
target is opt-in and rebuilds the mounted model using pinned inputs.
