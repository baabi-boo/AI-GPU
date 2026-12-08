# Optional duplex AXI path to four guarded RS memory lanes

The existing aligned full-beat AXI writer and two-credit reader
use separate foreground positions of the four-lane guarded RS
patrol service. The writer's unused read side is inactive. Neither
adapter loses its original address, burst, response ordering, or
byte-strobe checks; the wrapper has no second transaction validator.

Before any AXI address or data transfers, the existing banked RS
service must accept and register the trusted storage-format declaration.
The wrapper gates both sides of the AW, W and AR handshakes while
the media is closed. Sending traffic early does not create a hidden
accepted job. A rejected first format declaration does not turn into
a pending AXI operation or generate a fabricated B/R response.
No output response obligation is withdrawn after a successfully
mounted path starts working.

The two host paths share a guarded native fabric with lane-local
patrols. A correctable scrub can own one beat until the matching
repair terminal. A read arriving later for that same beat must wait
before its native request. A younger read on another lane can finish
first without releasing the earlier host read credit or passing
its AXI R beat. Independent masked-write B completion remains a
separate operation: it is not a general fence. The known
uncorrectable return is an AXI error, not a successful zero read.

This is the existing modeled RS storage mode and explicit per-lane
transport, not a default switch, physical memory qualification,
or a claim of deployed Chipkill. No external format translation,
coherence, reset recovery or arbitrary AXI profile is introduced.

Directed native evidence is pending.
