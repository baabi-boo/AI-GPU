# One fixed-header gzip member

The optional envelope accepts a single method-8 gzip member with
a fixed ten-byte header and `FLG=0`. It explicitly rejects optional
headers and concatenation. The wire layout and checksum conventions
follow [RFC 1952](https://www.rfc-editor.org/rfc/rfc1952.html#section-2.3.1).
The bytes after the fixed header and before the final eight bytes
feed the exact unchanged raw DEFLATE decoder.

An accepted output byte updates the reflected CRC32 and decoded
count. The little-endian CRC32 and ISIZE trailer must both match.
The raw decoder's typed terminal takes precedence over a bad trailer,
and a defensive output-count/LAST inconsistency is rejected before
the trailer checks. The byte stream, including LAST, is provisional
until the outer success receipt transfers. This envelope does not
write, roll back or publish memory. A sender which stops delivering
bytes it already declared must coordinate an abort/reset externally;
there is no input end marker or timeout on this interface.

## Reproduce

From a configured out-of-tree build with the pinned tools:

```sh
make wave16-de-gzip W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-de-gzip.json) records **27,864 checks
in 3,831 cycles** over 19 jobs. The independent C++ oracle binds
the actual pinned libz headers and dynamic library. It sees both
output-LAST held while the trailer is already complete and
an actual raw result waiting for the remaining trailer byte.
