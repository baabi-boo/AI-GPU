# Opt-in guarded-memory source for the zlib decoder

The guarded source binds the unchanged DXA byte feeder and HBM byte reader
to the optional checksummed zlib envelope. A caller supplies the exact
compressed byte count, expected output count, and an aligned trusted byte
window covering every physical beat the operation may read. The checks use
a widened exclusive end and reject an invalid range before sending a
command to the byte reader or decoder. A dedicated guard client issues
READs only. This does not authenticate the caller's window or give the
operation access outside the bytes the trusted binder authorized.

Only an accepted guard request creates an outstanding read. The genuine
typed, matching reply alone retires it. A mismatched reply cannot pay an
owed read; it can mark that read poisoned while the original completion
remains due. This fixed-tag interface does not detect replay of an
indistinguishable matching reply after tag reuse, and reset is coordinated.

Output data and the last flag are provisional, even after all bytes have
been transferred. A genuine source error stops additional reads and gives
that failure precedence over a later incomplete decoder result. Output
already offered to a stalled consumer is neither withdrawn nor changed:
that one held byte remains available until it is accepted. Once the
feeder, byte reader and true read debt have drained, the service resets
only its private feeder and zlib decoder and reports the exact number of
output bytes already accepted. The guard, byte reader and physical memory
controller are not reset. No freed byte is replayed or invented; the
service does not roll back an accepted prefix.

A completed, readable frame that fails Adler-32 is a distinct decoder
failure. A malformed header can cause a codec failure even when every
physical read succeeds; it does not permit an early read abort merely
because the header is invalid. The aligned source reads and the exact
decoder count can still drain the whole declared frame.

The directed workload uses actual guard, scheduler, controller, SECDED,
byte-assembly, feeding, and zlib RTL against a modeled dual-channel PHY.
Its stored-member fixture includes an unaligned start that crosses
physical beats, and verification compares actual raw codewords and
accepted provisional bytes independently. This is not a default DMA path,
stock coherent memory, physical media, or complete zlib interoperability
over all transports.


## Reproduce the modeled integration check

From a configured out-of-tree build with pinned Verilator 5.050:

```sh
make wave16-de-zlib-guarded-source W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-de-zlib-guarded-source.json) records **29,231 checks
in 2,123 cycles**. It covers the bounded read-only path, actual source
failure while decoded output is held, eventual acceptance of that byte,
recovery, and separate checksum and header failures with healthy reads.
The structural check retains inferred memories and does not qualify
full logic mapping or a physical implementation.
