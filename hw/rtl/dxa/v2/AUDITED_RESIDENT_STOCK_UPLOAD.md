# Optional audited source qualification for the stock tensor path

This projection preserves the P106 split host, original P104 lender,
P105 selector and existing stock consumer, and adds an independent
read-only audit on foreground c7 of the same modeled P91/RS memory. The
stock path still owns its original metadata c4 WRITE/c5 READ and demand
c6 READ transactions. These are independent of data proving the earlier
upload image. There is no second memory backing, no seeding from audit
responses and no original C6 snapshot change.

The P111 auditor sees original raw ownership, true selected final c0
accepted full-strobe upload words, actual old B and checked source release.
An accepted healthy audit report retains qualification for the matching
full source epoch. At IDLE the P105 selector may consider an exact source
only if both the original raw prepared condition and that retained epoch
proof are true. Existing P105 also reads this input for RESERVED owner
readiness. A separately generated `route_mask` depends only on registered
P105 state/slot and reset; it restores the exact raw prepared condition
for that already selected lane. At reset and IDLE the route has no bits,
so this bypass cannot select a new source. Original established debt,
joint drain, offer immutability and checked release are not masked by a
new audit VALID/READY signal, audit diagnostic, or separate status marker.

The c7 audit proves the observed backing value during the earlier read.
It is not a lock, authenticated snapshot, or promise that later c6 data
will still be clean. An actual c6 media failure after a qualified audit
must remain a distinct stock error path and not imply an audit replay or
force release. An upper c7 clean-but-wrong readback denies fresh stock
reservation only for its source, not another independently healthy
scope. Default topology and routed coherent P2 are unchanged. Physical HBM and
hardware performance were not evaluated.

## Measured verification

The [audited stock upload](../../../../docs/project/evidence/b2-wave-16/w16-dxa-audited-stock-upload.json) passed **338,517** checks across
four mounted model runs. In the normal and later-stock-error cases, the
same B stock offer stayed unaccepted while the original bulk B was held,
through both dedicated c7 READ payments, and during eight observations
when the typed report remained unaccepted with READY low. The first stock reservation came
after that report accepted, not merely after the original write response.

In the clean run, B and A each borrowed and released its own source,
decoded 72 bytes, and completed normal stock execution and retirement.
A separately encoded clean but wrong upper B readback gave a 64-byte
audit match prefix and no B loan. A executed and released independently;
the later exact B request was held refused. In the distinct later c6
error run, B had already passed both c7 reads. The later modeled stock
read failed, after 37 transient decoded bytes and 32 committed bytes at
each selected destination. Both failure roles drained, but neither a
normal group retirement nor a source release took place. A was not
consumed. In the cold run, the unsupported declaration handshook without
opening the path, no tested demand was accepted, and each lane refreshed
once. This is an optional modeled stock integration, not a default-path
or physical HBM result.

```sh
make wave16-dxa-audited-stock-upload W16_VERILATOR=/path/to/verilator
```
