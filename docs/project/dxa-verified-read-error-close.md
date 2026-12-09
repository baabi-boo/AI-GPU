# Retire an earlier write window after a verified readback error

The optional RV64 tile model can now close the original export write window
after the host accepts a correctly tagged readback failure. The verifier must
have accepted the read-window installation response, the actual read result
and the read-window revoke before it presents the upper failure. The passive
binder then requires an exact match to the accepted export and verification
identity, the same booked source reservation, the same still-live destination
write grant, and an actual upper ready/valid transfer. It does not drive the host's READY. Native status
and flags distinguish a clean mismatch, a matched media error, and a matched
corrected read. All three use a zero-byte failure report. The new option is
off by default; no wrapper ports, stock controller or default grant policy
change.

This preserves the original failed report. The independent stock write-window
disable still has to be taken and its exact REVOKED response accepted before
the grant is cleared. Early write media leaves its old grant installed in this
model; a bad CRC does not install one. Protocol, report identity and missing
paid-read evidence are not accepted as close authority. This is not broad
failure recovery, source re-use authorization or physical HBM qualification.

The mounted profile runs five cases (44,053 checks, 4,436 cycles): matching
readback, bad CRC, early write media, clean-read mismatch, and read media. The
two verified read failures each close the read window and then the write window,
with a separately held stock terminal on each. The corrected-read variant
is covered by the isolated native and generic mapped checks, not mounted.
The isolated native gate retains 39 default checks across six cases and adds
60 opted-in checks across eight cases. A separately compiled control fails
if a verified error with no paid native read is allowed through. Generic
mapped checks cover 18 default and 58 opt-in observations; they are not
full-device synthesis or hardware test results.

Check out measured source [`f0a40c8`](https://github.com/baabi-boo/AI-GPU/commit/f0a40c84b9d0cbb32ddec4ff3636fcd11ff7b7d9) and configure a separate RV64 B2 tile
build directory before running the named targets:

```sh
make wave16-dxa-verified-read-error-close W16_VERILATOR=/path/to/verilator
make wave16-dxa-verified-read-error-close-binder W16_VERILATOR=/path/to/verilator W16_BMAP_YOSYS=/path/to/yosys
```

The [machine-readable receipt](evidence/b2-wave-16/w16-dxa-verified-read-error-close.json) records exact source and build
identities. Earlier exact targets and receipts should be replayed at their
documented measured source, not reinterpreted as runs of this profile.
