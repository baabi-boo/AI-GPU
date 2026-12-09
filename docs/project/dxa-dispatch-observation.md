# Observe the actual raw stock dispatch

The tracked guarded queue exposes raw dispatch VALID, READY, ticket,
job epoch and tag, with passive forwarding through the host and banked
wrappers. The optional board now uses those ports in the ledger and
old-route quiet check. They neither request work nor change readiness.
The ordinary narrow cold simulator leaves all observations disabled.
This does not turn the entire optional proof assembly into production
hardware or remove every internal trace tap.

Use the [exact measured source](https://github.com/baabi-boo/AI-GPU/commit/9a924e09e0943f3a3d0c5330f99d22213bc2bf4b)
and a separate configured RV64 `aigpu-b2-tile` build:

```sh
make wave16-dxa-dispatch-observation   W16_VERILATOR=/path/to/pinned/bin/verilator   W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

The warm proof uses a separate, bounded test-only variant of the
guard. Its symmetric permit leaves the real queue's READY and the
service's incoming VALID both closed while an original dispatch is
held. Only the directed run and its separately compiled control enable
that hook. Eight samples retain
raw VALID and original ticket 576, epoch and tag with READY low,
without an accepted dispatch or new service lease. When both ends
reopen, that offer is accepted once and both original jobs retire.
Masking the observed VALID with READY in a separately compiled
control loses visibility of the real held offer at cycle 5095, before acceptance.
The control does not change the actual dispatch handshake.

All 23 earlier warm outputs match with the test hook disabled. The
new held case brings the warm total to 2,500,745 checks.
The separate cold build uses the tracked guarded queue with no hold
hook. All seven CLI invocations in its file-fed regression suite
and all 24 retained input/output files match the prior baseline. This is optional modeled verification, not default
deployment, timing, physical qualification or another generation.
