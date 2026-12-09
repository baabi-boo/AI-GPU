# Observe original stock retirement separately from host payment

The guarded queue exports two passive events through its host and
banked wrappers. The retirement event is the actual known stock
retire VALID and READY handshake. The other event identifies a valid
original terminal expressly classified as nonreusable, not just a
low READY. Each carries the original ticket and job epoch; otherwise
its payload is zero. The optional board feeds real retirement into
the ledger. These ports neither grant dispatch nor change queue
control. Observation stays disabled in the ordinary cold simulator.
Unrelated dispatch and other modeled observation taps remain.

Use the [exact measured source](https://github.com/baabi-boo/AI-GPU/commit/910000bf7bf4404dc6f32bad43cb2e9411bb8c42)
and a separate configured RV64 `aigpu-b2-tile` build:

```sh
make wave16-dxa-retire-observation \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

The two new mounted cases hold a genuine original host result before
payment, when neither event may appear. The healthy first payment
reports the actual stock queue retirement of ticket 576, and the
original pair retires through 640. After a genuine error on the second
completion-write B, the later paid original host result carries the
same ticket and epoch but is nonreusable. No fifth retirement occurs;
the qualified tail stays
640 while the retired tail stays 512. A separately compiled one-site
inverse crediting that nonreusable event as retirement fails at
cycle 5360 before the host payment edge samples.

The 21 earlier mounted results still match byte-for-byte. The two
new scenarios bring this mounted total to 2,355,402 checks.
The separate narrow cold executable also matches all 24 previous
ECC-era CLI files across seven actual invocations. These are modeled
checks, not a physical or default deployment, performance, or sixth
generation qualification.
