# Optional L2 clean paired permission directory

This standalone RTL keeps independent lower/upper clean reader masks for
two local readers in one full 128-byte line record. It is a trusted
internal metadata interface. It is not a CPU data grant, an external
authentication boundary, or an alternative interpretation of the stock
single-reader-vector snoop filter.

One protected 64-bit payload holds the common tag and partition and both
half masks. The live flags must equal their respective nonempty mask;
a vacant row is the all-zero canonical payload. Each way contains one
real 72-bit SECDED RAM, not an independently updated side table.
Cold initialization physically stores the encoded zero in each set
and way before allowing intake. Ordinary decode verifies the full tag,
the exact partition, a single matching way and the selected half. A
foreign partition does not cause a second copy of a live tag.

Only one captured command is owned at a time. Read-only INSPECT reports
the actual metadata; it does not authorize a requester. A duplicate clean
reader returns its separate non-mutating result. The real encoder result
precedes the one-way physical write. A successful mutation is offered
only after the same physical way is reread and the expected clean
codeword decoded exactly; the held receipt is immutable until public
acceptance. Releasing the last lower reader does not remove a live
upper reader. The final live-reader release writes the same way to the
canonical zero row. No replacement is performed on a full set.

A corrected lookup is denied without a write. An uncorrectable or
otherwise noncanonical decoded row is not a vacancy and parks the
engine. If an actual write occurred but reread fails verification, the
reply reports an unverified commit and parks; it does not grant
permission or claim rollback. Diagnostic modes perturb only a selected
modeled decoder input before the original ECC/semantic checks.

Default RTL elaborates eight sets and four explicit 72-bit RAM
instances. The isolated native fixture uses eight sets and one way
for a reachable full-set test. Neither is a claim of mounted
coherence, dirty ownership, default routing, reset recovery,
physical memory fault qualification, or measured silicon behavior.

## Reproduce

Configure the exact checkout out of tree for `aigpu-b2-tile` and run
`make wave16-l2-clean-paired-permission-dir`. It separately compiles
five WAYS=1 controller models and the known-values package fixture.
The four diagnostic models each change only one decoded-input source
site; the SRAM and terminal logic are otherwise unchanged. The
technology-independent default 8-by-4 structural check is separate
from this target and the nominal one-way runtime test.
