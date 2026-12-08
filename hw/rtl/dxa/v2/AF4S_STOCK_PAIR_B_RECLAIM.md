# Optional owned reclaim of a failed open AF4S scratch image

The fixed N8/K32 path is an opt-in sibling of the existing AF4S
stock-role pair. A checked production projection reuses the frozen
publisher, stock role pair, and guarded HBM interfaces without adding
a second command sink. The original eight-client service is unchanged.

The public preparation error is not proof that a final write occurred.
The recovery sibling observes the original publisher's exact MX_B
request and the accepted physical write at that beat. It requires
the matching full transport token and error, the original guard
WRITE error after the paid physical failure, and the owned publisher
result. A read-before-write error may produce the same public code,
but does not make the allocation eligible for reclaim.

The old owner first accepts the original failure. A separate trusted
binder may then admit reclaim with the old epoch and an attestation
of exclusivity. The ninth guard client issues one write at a time:
the two complete B beats, the low 32 bytes of the MX_B beat, and
the low eight raw-scale bytes. The final two writes are masked and
preserve unowned bytes. Neither descriptor memory nor source memory
is part of this cleanup. Attempted credits are real guard admissions;
paid credits are matching clean WRITE acknowledgments.

A failed cleanup or protocol violation quarantines the old allocation.
A held transaction is not withdrawn. A held historical cleanup result
does not itself release scratch. A matching accepted clean result
allows a later separate checked release, provided the service is still
quiet and fault-free. Otherwise valid scratch-allocation claims with a
non-increasing epoch or either role's non-increasing sequence remain
ineligible. Those high-water values
include admitted jobs that failed before they bound the stock role pair;
coordinated reset is outside the in-flight contract.

This is the modeled guarded-memory lifecycle only, not automatic
recovery, physical rollback, secure sanitization, or a claim that
unrelated configurations and proprietary formats can be recovered.

## Configured modeled evidence

The [owned AF4S scratch reclaim path](../../../../docs/project/evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-reclaim.json) passed **82,771**
checks on recovery and a newer stock job. After one matched modeled MX
write error, the trusted owner authorized four guarded cleanup writes.
For each of the four cleaned beats, the newer job's normal read-modify-write
traffic verified the reclaimed bytes and untouched neighboring bytes before
writing to that beat. It then executed both
checked stock loads. Separate runs denied an old command, denied reclaim
after an MX read error, and kept scratch locked after the second cleanup
write failed. The previous healthy stock load also passed.

```sh
make wave16-dxa-af4s-stock-pair-b-reclaim W16_VERILATOR=/path/to/verilator
```

The actual cleanup writer accepted all four requests and saw all four
matching clean replies before reporting clean completion. In the cleanup
error run, it attempted two writes and recorded only the first as clean.
The protected upper bytes of the masked beats were not part of cleanup.
The new job's normal read-before-write traffic provided the four
modeled read witnesses; there was no added physical readback command.
