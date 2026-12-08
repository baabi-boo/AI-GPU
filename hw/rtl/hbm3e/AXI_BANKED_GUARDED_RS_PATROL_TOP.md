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

## Configured modeled evidence

The [optional AXI path to four guarded RS lanes](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-patrol-top.json)
passed **9,084** checks after mounting and **1,091**
with a rejected first format declaration. When mounted, an older
read waited for its beat's repair. A younger guard read completed
first, and an independent masked write completed, but the younger
read could not pass the older AXI response. A separate uncorrectable
read returned zero data and SLVERR without a rewrite. The rejected
format accepted no AXI transaction while all four lanes still refreshed.

```sh
make wave16-hbm3e-axi-banked-guarded-rs-patrol-top W16_VERILATOR=/path/to/verilator
```

The repair block prevented a new native offer for the same beat; it
was not a native request already offered and stalled. The younger
read was accepted by its guard and paid, not by the host out of order.
The test checks the exact merged 64-byte write, including untouched
bytes reconstructed by RS correction, and pays its B response while
that repair is still owed. Generic Slang/Yosys structural checks
reported zero problems; they do not measure timing or area.
