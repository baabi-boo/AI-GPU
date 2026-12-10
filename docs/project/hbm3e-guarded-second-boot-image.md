# Replay the guarded second HBM boot image

An optional wrapper uses the unchanged one-image provisioner. It admits
at most two full write/verified-readback images. The first accepted proof
does not itself authorize another image: the caller supplies the exact
retired ID and independently measured lower idle. The wrapper gates
public and stock-facing handshakes on a known live reset state. Only a
known coordinated reset or an authorized idle reinitialization resets the
private leaf; it does not reset the stock guard, scheduler, controller or
PHY. The next image must use a strictly higher nonzero boot ID and the
disjoint upper client-tag bank. A foreign or unknown return identity is
not allowed to spend current source debt.

In a clean RV64 `aigpu-b2-tile` configuration:

```sh
make -C hw
make wave16-hbm3e-guarded-boot-rearm W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
make wave16-hbm3e-guarded-boot-rearm-four-state W16_BOOT_REARM_IVERILOG=/path/to/iverilog W16_BOOT_REARM_VVP=/path/to/vvp
```

The configured source was [`84420df`](https://github.com/baabi-boo/AI-GPU/commit/84420df254526b7e480aa62c4fc28b8a53e11bf7). The real stock guard/controller
plus a deterministic PHY backing accepted and paid two images on IDs 71
and 72 without resetting that lower transport. Each of the three beats
in each image was written and verified. The native test independently
checked exact address, operation, payload, and returned native token,
not just traffic totals. The four-state tests exercised the new wrapper
with an explicitly pin-only surrogate for the stock leaf. They do not
qualify unknown-state behavior in the complete stock transport. Mapped
proofs are bounded directed traces. All source roles of the prior mounted
product remain byte-identical because this wrapper is not selected there.

This milestone takes the retirement ID from the test caller, not from
the live cold source's payment. It does not integrate a second cold job
or qualify physical HBM. See the [machine-readable receipt](evidence/b2-wave-16/w16-hbm3e-guarded-second-boot-image.json).
