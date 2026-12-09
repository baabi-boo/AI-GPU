# Close the protected readback window before reporting

The optional P162-derived verifier issues a distinct disable operation
after the actual independently protected readback. An accepted config command
is not enough: the old read grant stays installed while its REVOKED response
is held, but the stock guard has client intake closed. The window clears
only when the verifier pays the exact response. Until then, no public verification report can appear. An opt-in
parameter keeps the existing ports and leaves default behavior unchanged.

The mounted run covers five cases and 43,718 checks in 4,394 simulation
cycles. The matching read, clean read mismatch and read-media error each
accept one actual stock REVOKED response after 11 held samples, end with the
read grant cleared, and preserve their original install/read status and
verification classification. The bad CRC and write-media error cases
never earn a verifier read window and do not send a revoke; their original
input-fetch traffic is separate.

A separate focused owner gate reruns the 456 historical default checks
across 20 scenarios. The opt-in owner passes 221 checks across four cases
including held close, late fault, wrong tag and wrong config response status.
An exact owed close can drain despite later fault, retaining the original
install/read fields in a protocol-failure report. A refused or missing
response does not manufacture closure: the old grant can await reset.
A compiled default-off control is rejected by the opt-in fixture after the
original read because an upper report appears without a paid revoke.

This closes only the protected readback window in the optional model.
It does not revoke the earlier write aperture, authorize a new job,
implement multi-job reuse, or qualify full-board synthesis, timing or
physical memory.

Check out the measured source [`3948e0d`](https://github.com/baabi-boo/AI-GPU/commit/3948e0dae320edae7f7f88fa7e2763eca49abfca) before preparing an out-of-tree
B2 RV64 build:

```sh
make wave16-dxa-readback-revoke-owner W16_VERILATOR=/path/to/verilator
make wave16-dxa-readback-revoke W16_VERILATOR=/path/to/verilator
```

[Case and proof hashes](evidence/b2-wave-16/w16-dxa-readback-revoke.json).
