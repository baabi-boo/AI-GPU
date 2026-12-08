# Pre-cache private RV64 mailbox aperture

This opt-in router accepts the actual stock data bus shape before a
cache or translation layer. Ordinary accesses keep every request
field, original tag and physical port. Only a full-address match and
the actual P53 typed I/O predicate select the private mailbox. Its
tag adds the originating physical port and is stripped back to the
original tag only when the matching read returns to the correct core
port. Equal original tags on different physical ports remain distinct.
The stock source must keep each in-flight full read tag unique on its
own port across both destinations; a stale same-tag replay is not covered.
A malformed cell or strobe that meets the private selection predicate
does not escape to ordinary memory; the real P53 reports its existing
neutral/error behavior.

A mailbox read reserves its lane through the originating port's actual
return acceptance. Ordinary posted writes do not earn a read receipt.
An ordinary fence cannot displace an already offered or owed mailbox
request, and an accepted native fence keeps new mailbox work out until
its actual tagged return pays. Competing ordinary and private returns
do not replace an already offered result while the core holds it.

Local quiet alone does not certify a downstream posted write. The
router combines explicit current-owner ordinary drain with empty local
debts. Invalid or foreign returns cannot spend valid read debt. Sticky
routing diagnostics suppress qualified drain until a coordinated reset;
already legal traffic can still settle.
The surrounding owner still needs its authentic P53 ACK and tagged
kernel lease; this module does not authorize a phase change, stock
socket, cache policy or physical address isolation.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-mailbox-aperture W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-mailbox-aperture.json) records 4,406
checks over 182 cycles. It exercises two stock-compatible
D-side ports, the actual P53 mailbox and genuine stock DCR flush token
against a modeled, independently tagged ordinary memory endpoint.
There is no firmware, actual cache, production core hookup, or device
qualification in this fixture.
