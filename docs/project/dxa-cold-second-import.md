# Second guarded import after the paid second lease

This opt-in cold tile admits one separate second import after the first result,
its verified close, the new boot, and an actual fresh stock tensor-memory
lease. The first source and store routes cannot regain authority after the
registered handover. A fixed new source-tag range and a fresh pair of store
tags distinguish the second transaction from the prior import. The new
descriptor must match the second boot epoch, use the confirmed allocation,
and remain inside the verified source aperture.

The new importer shares the real stock tensor-memory ST and guarded source
ports with the retired first context. It must observe the required actual
bank origin, exact address and data, and both corresponding typed ACKs. The
second receipt remains separate from the first result. It does not create
destination authorization, another compute start, or another host result.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-import-boundary W16_VERILATOR=/path/to/verilator \
  W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-guarded-cold-second-import W16_VERILATOR=/path/to/verilator
```

The mounted simulation uses genuinely different decoded bytes on the second
boot image. It checks a held successful second receipt, an old-tag alias
rejected before acceptance, and a paid CRC-failure receipt with neither TMEM
ACK nor bank mask. The CRC failure is a typed device rejection, not a
transport timeout. The second lease stays live in these fixtures; the proof
does not claim a second lease close or second stock TMEM load/readback. The only 64-byte host
output is the already verified original result. This is pre-silicon evidence.

Configured named source: [`54bd6c2`](https://github.com/baabi-boo/AI-GPU/commit/54bd6c280c84adc50514c9cb83950fd8c56c1b08). See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-second-import.json).
