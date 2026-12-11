# Replay the passive tensor-memory full-write origin witness

This optional classifier asserts provenance for a modeled bank
full-write and only when every accepted lane contributing a nonzero byte
mask agrees on one identity. It does not alter READY, addresses, data, or
writes. A zero-byte-enable lane can be accepted by the stock crossbar but
cannot confer ownership. Conflicting, unknown or foreign contributors
withhold the witness. The serializer companion keeps pending metadata
beside the older data even if a newer producer presents its next batch.
It invalidates uncertain ownership on a sampled unknown reset or an
uncertain new wavefront instead of reusing the earlier writer's token.

In an out-of-tree RV64 aigpu-b2-tile build:

```sh
make -C hw
make wave16-tmem-full-write-origin W16_VERILATOR=/path/to/verilator \
  W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
```

Configured source [`4150e42`](https://github.com/baabi-boo/AI-GPU/commit/4150e42641948ec9d4c19f022ca1d1839527bfa3) ran eight reducer, nine crossbar, eight
serializer, and nine native ECC SRAM readback checks, plus eleven four-state
reducer and twenty four-state stock serializer checks. The latter use the
actual stock conflict serializer. Its deferred lane grants the new data
and address without inheriting the old token on uncertain inputs.
A separate direct control reproduced stale attribution with the earlier
companion and the same extended fixture.

The native fixture supplies the writer token and projects the commit
predicate from the actual accepted all-byte SRAM pins. It uses the real
conflict serializer, write crossbar, and ECC SRAM with readback, not the
stock bank-array export, stock ST engine, or mounted import owner. Existing
mounted-product sources and manifest were byte-identical to P231; this
milestone does not assert a new integrated mounted replay.

See the [machine-readable proof](evidence/b2-wave-16/w16-tmem-full-write-origin.json).
