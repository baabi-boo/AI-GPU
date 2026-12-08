# Mounted paired release: post-write readback fault

This optional test verifies the failure boundary of one paired clean
PUTS in the P135 mounted RTL model. It does not add a product injection
port, change default routing, or claim hardware qualification.

The original release performs one directory SRAM write and reads back
that same way. The test projection alters one bit only at the actual
selected verification decoder input for the exact captured request.
The projection leaves the newly written SRAM word and its raw reread
unchanged; only the decoder operand differs. The stock decoder reports
a correctable error, but the reread is not a clean exact verification.
The directory pays `COMMIT_UNVERIFIED`, not a verified commit. The
public response is a held clean NACK, never a writeback ACK. No data
request is issued by the failed release.

The observed row is the content written before the fault, not an
authoritative permission receipt. It persists through public NACK
acceptance; the test does not imply rollback or repair. The unaffected
home pays a warm response with the same numeric ID while the failure
is held, without another backing request. A legal successor offered to
the failed home while the NACK is held remains valid and unaccepted
through old public payment and for eight sampled cycles afterward.
This is scoped parking in the test, not general recovery coverage.

## Reproduce

Configure the exact repository out of tree for `aigpu-b2-tile` and run
`make wave16-p2-clean-paired-release-verify-fault`. The target freshly
builds the selected variant. The unmodified P135 paired-release target
remains independently available.
