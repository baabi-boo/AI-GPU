# Opt-in zlib envelope around raw DEFLATE

The wrapper accepts one exactly sized RFC1950 zlib member and an exact
expected decoded length. It leaves the raw RFC1951 engine and all
existing DE ABI routing unchanged. It only supports CM=8 with a full
32 KiB window declaration (CINFO=7), a correct FCHECK, and no dictionary.
Valid smaller windows and FDICT are recognized but unsupported; FLEVEL
is advisory and ignored. This is not gzip, Bitcomp, concatenated framing,
format autodetection, or general runtime window negotiation.

The two header bytes are consumed and checked before the unchanged raw
decoder is launched exactly once in mode 2. The declared payload is
the full input minus the two header and four trailer bytes. The raw
engine accepts its own exact payload and output bounds; extra or
missing body bytes are rejected. Invalid headers or too-short
declarations drain the exact promised input and do not launch raw.
The caller must deliver the promised bytes or reset all endpoints
together. The envelope is not a stream resynchronizer or timeout.

The last four bytes form the Adler-32 trailer in network byte order.
The wrapper accumulates both Adler sums modulo 65521 from only actual
accepted output bytes. It can accept the tail even if the final output
is held; conversely, the child terminal waits until the trailer has
arrived. A raw failure takes precedence over checksum failure. A
held final result is the only success signal; output bytes and the
last-output flag are provisional and do not imply rollback or
publication. No existing raw decoder is modified.

| Status | Meaning |
| --- | --- |
| 0 | Verified member |
| 1 | Declared outer frame too short |
| 2 | Malformed CMF or FLG |
| 3 | Valid framing needs an unsupported window or dictionary |
| 4 | Actual raw DEFLATE failure (raw error sideband is valid) |
| 5 | Actual raw DEFLATE succeeded, but the trailer checksum differs |


## Reproduce this scope

From a configured out-of-tree build with pinned Verilator 5.050 and the
pinned libz 1.3.1 reference:

```sh
make wave16-de-zlib W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-de-zlib.json) records **123,390 checks in
16,602 cycles**, across 15 member cases and 16 independent libz checks.
It covers empty, stored, fixed-Huffman, and dynamic-Huffman bodies;
a last-byte trailer hold, a late final output, raw-error precedence and
bad Adler rejection after 257 provisional bytes. The structural check
retains inferred memories; it is not a full logic mapping or device result.
