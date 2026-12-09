# Retire the export write window after its early media failure

The optional RV64 tile model can close a write-only window even when
the original export fails before readback. The real egress owner
must first pay its matched native WRITE media terminal, then the host
must accept the original zero-byte WRITE_MEDIA report. An offered but
unaccepted report cannot authorize cleanup. The binder still checks
the captured epoch, descriptor, command tag, full destination, exact
source booking and live write grant. Missing payment, protocol faults
or mismatched identity fail closed.

The accepted media report authorizes only the independent stock
write-window disable. The write grant stays installed until the
specific REVOKED response pays. No readback command, read window
or verified result is produced on this path. The original failure
remains a failure. Closing the window does not undo a media error,
reopen the source booking, or authorize a new job. The option is
off by default and does not change the existing interface ports.

The mounted model passed five cases (44,177 checks, 4,450
cycles). The new early-error case paid one actual stock WRITE media error
receipt, issued no readback, held the original failed report, and then paid the separate stock revoke. The other four complete raw traces
matched P213 exactly. Isolated native checks covered 7 default and
51 enabled observations, plus two independently compiled negative
controls: missing native payment and premature use of host VALID.
Generic mapped checks covered 14 observations with both error options off
and 42 with both on.
These are modeled and leaf proofs, not full-chip synthesis, timing,
or physical HBM validation.

Replay at measured source [`cd33497`](https://github.com/baabi-boo/AI-GPU/commit/cd334974ce3e3dd9e74f410fb971fa2c3c1e00ca) in a configured, separate RV64
B2 tile build:

```sh
make wave16-dxa-paid-write-media-close W16_VERILATOR=/path/to/verilator
make wave16-dxa-paid-write-media-close-binder W16_VERILATOR=/path/to/verilator W16_BMAP_YOSYS=/path/to/yosys
```

The [machine-readable receipt](evidence/b2-wave-16/w16-dxa-paid-write-media-close.json) identifies exact inputs and
outputs. Replay older profiles at their original measured source.
