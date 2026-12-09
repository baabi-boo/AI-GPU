# Public observation of the actual queue stage

The tracked host wrapper exposes the actual stage VALID, READY,
ticket, job epoch and tag as passive wires. The banked wrapper
forwards them. Disabled outputs are known zero by construction;
the enabled outputs preserve raw VALID with READY low. They neither
authorize nor feed back pressure. The optional board feeds the ports
to the ledger for stage observation and uses raw VALID in its old-route
quiet check. This does not remove other
bench-only internal observations, including dispatch and retire taps.

Use the [exact measured source](https://github.com/baabi-boo/AI-GPU/commit/904c6b5814070414bb03579299b3694ce0915db5)
and a separate configured RV64 `aigpu-b2-tile` build:

```sh
make wave16-dxa-stage-observation \
  W16_VERILATOR=/path/to/pinned/bin/verilator \
  W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

After both real metadata returns, the new mounted case used the real
queue stop input to stall the second fifth descriptor. Eight sampled
cycles showed raw VALID with READY low and unchanged ticket 640, epoch
and tag. No stage credit moved. Releasing the stop paid that same stage
once; both original fifth jobs then completed and retired. A separately
compiled one-site inverse masking observed VALID with READY lost the
genuine held offer at cycle 5034, before a transfer.

The 20 prior mounted results still match byte-for-byte (1,933,715 checks);
the new probe has 145,322 checks. The ordinary narrow cold simulator
leaves observation disabled, and its seven real CLI invocations match
all 24 files in the verified ECC-era corpus. The active warm proof still
uses a bounded board/variant. No physical, default-deployment or
sixth-generation qualification is claimed.
