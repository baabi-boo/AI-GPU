# Guarded cold source loading for the tensor job

P149 supplies the three compressed source beats to the existing guarded
job through actual stock writes. Their byte windows are [0x240, 0x280),
[0x280, 0x2c0), and [0x2c0, 0x300). The original source readers remain
guard clients 0 and 1, and result AXI remains client 2 within [0x340, 0x380).
The new boot provisioner is client 3 of the same guarded HBM controller.

The cold host stream contains one aligned 64-byte beat at a time. For
each beat, the provisioner waits for the matching write terminal and
then pays a separate guarded read result. It compares that read result
with the original bytes. The source fence separately tracks actual
accepted READ/WRITE tokens on both PHY lanes. Other commands do not
create data debt, and a different full token cannot pay it. Fresh
descriptor permission requires a matching paid clean stock report for
all three writes and readbacks, then a later healthy mounted edge with
no pending or newly accepted PHY data request. The first cycle with
registered source permission can accept the waiting descriptor. Earlier
offers stay unaccepted. There is no handoff reset or path around the
shared guard.

A history flag records a qualified source; only the separate live flag
can admit a fresh descriptor. A later fault closes fresh admissions and
prevents new healthy job publication. It does not rewrite a held result
or retract an already owned response. This is cold-only, one mount and
one descriptor per coordinated reset. No warm update or rollback is
promised. A typed boot media failure is not a protocol fault, and an
already completed write is not rolled back when a later read fails.

Configure an out-of-tree `aigpu-b2-tile`, XLEN=64 build with pinned
Verilator 5.050. Set `W16_VERILATOR` to its executable and
`W16_P141_VERILATOR_ROOT` when the toolkit is not adjacent. Run
`make wave16-guarded-cold-source-fence-unit` to check the isolated pin
boundary, and `make wave16-guarded-tensor-job-cold` for the real modeled
composition. The named build derives two reversible, exact-source
views of P147/P148 without changing their original source or the
default hardware build. It retains raw receipts and an archive ledger.

The positive fixture begins with absent source slots. Only an accepted
modeled PHY WRITE with a matching successful completion can populate
one. The verification READ returns the actual stored codeword, not the
golden input. After boot handoff the original modeled job and independent
AXI result read complete. The negative supplies a genuine matching
error to the third boot READ after all three model writes and two
clean readbacks; no runtime descriptor is allowed. This does not qualify
physical memory, chip timing, a host ABI, or fault recovery.
