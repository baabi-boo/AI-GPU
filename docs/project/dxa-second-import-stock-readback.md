# Stock readback of the second imported tensor

The optional readback runs after the actual second import receipt pays. It
checks the receipt's fresh boot epoch, allocation cookie, both store ACKs,
and all full-bank write bits. The previously recorded stock load tag
classes are excluded from the new request. Publication by itself has no
readback authority.

The owner issues one stock load for row 3 and one for row 6. Its receipt
contains the observed row bytes only after both typed LD replies, with
separate status and corrected-ECC bits. A fresh request cannot escape scope
loss; a previously exposed stalled offer can finish its real handshakes but
cannot authorize data after a fault. A typed uncorrectable-read failure is
distinct from an unowned or malformed response.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-import-readback-owner W16_VERILATOR=/path/to/verilator
make wave16-dxa-second-import-readback W16_VERILATOR=/path/to/verilator
```

The 55-check owner test uses assertion-enabled Verilator (two-state).
The mounted test compares all 128 actual stock LD bytes to independent
decompression of the second, different gzip fixture. The readback
receipt is held before acceptance. Old-tag and CRC-failed imports do not
open the readback route. This does not run a second compute, export a
second host result, or qualify any physical hardware. The 64-byte host
output is the unchanged first result.

Configured named source: [`56f1636`](https://github.com/baabi-boo/AI-GPU/commit/56f1636d1c7e49bd6cd5c402b972b4181729da72). See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-second-import-readback.json).
