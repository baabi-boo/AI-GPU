# Retire the earlier write grant after the matched result pays

The optional verified export has separate write and readback windows. P211
already retires the latter before presenting the verification report. P212
leaves the older write window installed throughout the original matching
report and authorizes a separate disable only after that report is accepted.
A passive binder observes real accepted export/verification events with
exact retained epoch, source reservation, destination and descriptor tags.
It does not control the host report's READY.

The previously installed write-grant owner issues a distinct disable through
the real stock config port. The old write grant stays installed with intake
closed while its actual REVOKED response is held. Only the exact tagged
payment clears the modeled stock window's installed bit and the owner's
logical grant. A passive witness records that matching paid terminal instead of mistaking the healthy drop
for an unexplained fault. The close-complete and witnessed-closed outputs
are sticky observations, not a separate host completion handshake.

The mounted run covers five cases, 43,857 checks and 4,408 cycles. In the
matching verified case the write close takes once, the real response holds
for eleven samples, and it pays once; the earlier readback close still
happens first. The clean-read mismatch, read-media and write-media cases
do not authorize this healthy-path write close and retain the prior write
grant. Bad CRC does not install a write grant. Fault and error cleanup beyond
these cases is not implied.

Separate strict native component gates preserve the legacy grant and witness
results and cover the opted-in binder and witness. Two compiled controls
reject treating held report VALID as payment and treating an exactly witnessed
paid close as an unexplained grant loss. Existing external façade ports are
preserved; legacy hierarchical probes and historical exact builds remain
tied to their measured checkouts.

This is an optional pre-silicon model, not full-device synthesis, timing
qualification, physical HBM validation, or authorization of a new job.

Check out the measured source [`3acf8b3`](https://github.com/baabi-boo/AI-GPU/commit/3acf8b338e44cce0802cc2c27fbf798e7530106e) before preparing an out-of-tree
B2 RV64 build:

```sh
make wave16-dxa-verified-write-close-leaves W16_VERILATOR=/path/to/verilator
make wave16-dxa-verified-write-close W16_VERILATOR=/path/to/verilator
```

[Mounted and component receipt hashes](evidence/b2-wave-16/w16-dxa-verified-write-close.json).
