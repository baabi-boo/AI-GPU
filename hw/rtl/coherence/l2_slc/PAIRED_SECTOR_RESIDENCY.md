# Paired sector residency in the stock data bank

The opt-in leaf keeps one tag and replacement way per 128-byte line.
Each of its two 64-byte sectors has its own validity and dirtiness. The
leaf reuses the existing ECC encoder/decoder and SLC data bank; it does not
maintain a second resident payload store. At four sets, four logical ways
and two banks, the bank's physical way is the logical way followed by
address bit 6. The existing bank therefore supplies 32 distinct rows of
576 bits, including ECC. This fixed profile does not change the default
stock datapath or yet connect the leaf to the coherent SoC.

Commands are accepted one at a time. A read with a matching line tag but
a missing selected sector is a sector miss and does not read the bank.
Installing that missing sector uses the same logical way and leaves the
sibling's validity, data and dirty state alone. An already-present sector
cannot be overwritten by a duplicate clean install. A write hit updates
only the selected sector and marks it dirty. Wrong-partition commands do
not make a matching tag eligible. An actual bank read supplies successful
data; an observed bank write acknowledgment is not itself evidence of the
written bytes, which the passive verification board checks in the real
SRAM row.

When replacing another line, the leaf retains that old line's tag,
partition, valid/dirty bits and actual data-bank rows. Each dirty sector
has its own full-strobe write and matching typed completion, in lower
then upper order when both are dirty. The original victim's address includes
its original sector bit. The new command ID tags the serial requests.
Neither offering nor accepting an outbound request retires its debt.
The first successful receipt changes only a transient paid bit. The new
tag and row cannot commit until every old dirty sector has paid; release
follows the actual new bank operation and acknowledgment.

If the second typed write fails, the attempted replacement is canceled
and the leaf parks with the original metadata and both dirty data rows
retained. It does not assert that the first successful write was undone
or that a parked line can resume without recovery. An early or wrong-sector
receipt is refused rather than reinterpreted later; it does not pay the
genuine outstanding write. The interface cannot distinguish an exact
stale record after reuse of all identifying fields. Bank integrity errors,
typed modeled write failures and a public held result remain separate.

This is a cache-storage and writeback-control checkpoint with real RTL
SRAM banks and a modeled typed backing responder. It is not a qualified
upper-sector coherent SoC, protocol-wide snoop/replacement implementation,
physical HBM path, chip timing or persistence guarantee.
