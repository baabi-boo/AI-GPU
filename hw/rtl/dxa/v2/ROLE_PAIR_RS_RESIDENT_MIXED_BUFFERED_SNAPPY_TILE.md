# One mixed host for the protected resident stock model

The optional wrapper connects the existing single-writer mixed AXI
dispatcher to the original two private ports of the protected resident
stock model. The existing scalar and bulk validators and the stock,
guard and backing paths are unchanged. The two-write dispatcher is a
different optional target; it is not used here.

The original protected fill observer is downstream of the wrapper. It
sees only the original private bulk AW, W and B handshakes and their
actual lower receipts. A public response selected from the scalar
profile cannot certify a protected bulk upload, even if its numeric ID
matches the armed fill ID. The new host dispatch fault remains separate
from the original internal stock dispatch diagnostic. Existing SCOPE
and PERF ports pass through structurally; the tests do not separately
qualify alternate feature builds.

The [mixed protected-stock ingress](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-mixed-buffered-snappy-tile.json) passed
**346,447** checks across four modeled cases. In each
mounted run, a true scalar masked write to the protected B upload
window returned its original local error with the same numeric ID as
the fill. It issued no downstream media write and earned no bulk
upload credit.

After both genuine original bulk WRITEs for B returned, a separate
scalar read used the other profile while the original bulk B stayed
held. The one matching modeled READ returned the expected eight bytes,
in their original lane, and the scalar R paid before the old bulk B.
B was still not prepared at that edge. It became eligible only after
its own original bulk B was accepted. In the **140,573**-check
clean case, real stock groups B and A then completed sequentially,
with four architectural load probes, checked drains and source
releases.

The **60,831**-check error case injected a matching error
into the later original c6 upper-B READ, distinct from the earlier
successful scalar audit of the same upper beat. The decoder reached
37 bytes; exactly 32 per selected consumer committed. B did not
retire normally or release, and A remained prepared but unlaunched.
The **142,348**-check corrected-first case preserved the
typed first c6 correction. A distinct second original READ returned
clean during B; B then A completed normally. The
**2,695**-check cold case accepted the wrong first declaration,
refused the tested data and stock offers, and observed one refresh
on each modeled lane.

This is qualification of the opt-in pre-silicon model on the exact
paths tested. It is not physical HBM qualification, hardware throughput,
concurrent stock groups, arbitrary AXI, fresh media verification on a
snapshot hit, coherent ownership, equal-tag replay protection, or a
default-route change.


```sh
make wave16-dxa-rv64-guarded-role-pair-rs-resident-mixed-buffered-snappy-tile W16_VERILATOR=/path/to/verilator
```
