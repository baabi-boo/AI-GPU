# Detailed guarded transport client

The optional C++17 `vortex::dxa::transport_client::Client` connects the
[trusted P168 transport](../../../../hw/rtl/dxa/v2/B2_GUARDED_HOST_TRANSPORT.md)
to host software. The existing guarded session and default runtime
remain unchanged. The caller owns one trusted, reset-delimited profile.

Copying a command into the transport is not a lower queue acceptance.
The client holds a dedicated management token and commits the nested
operation only after the matching actual lower-taken disposition.
Trusted setup has its own paid mask, response and interruption receipt.
A taken BOOT keeps its older separately owed token while seeds use
younger management tokens. An unissued seed has no lower credit and
does not dispose of the older original BOOT receipt. Actual activation,
ingest receipt and the two doorbell Bs are distinct observations.

Only a paid matching HOST report stores the detailed result. Its
full ticket, epoch, tag, and two original completion-write responses
remain separate from the complete original service payload. The payload
carries publication/fetch outcomes, child and aggregate status/masks,
codec status, three per-CTA committed byte counts, and the original
lease fault indicator. The host reads named fields, not an assumed
C++ packing or recreated outcomes.

The client refuses an early HOST notification or out-of-range service
fields before calling the nested session. Once HOST is due, the session
still checks the full identity and both B responses. An early HOST
notification cannot make an already owed HI B unpayable. Premature
activation cannot spend an older separately owed BOOT result. Stop or malformed input closes fresh commands, without
automatic retry, reset, ownership release, or a proof of hardware reuse.

| Fresh modeled case | Checks | Observed outcome |
|---|---:|---|
| Two healthy descriptors | 25,625 | Both paid reports retain the exact original fields and two distinct full identities despite the same tag |
| Third seed write media error | 3,092 | One speculative capture is never taken below; matching older BOOT denial and younger unissued disposition remain separate |
| Second-slot upper metadata media error | 6,757 | Original typed denial; A remains staged; no doorbell |
| Wire-valid second descriptor with bad span | 6,775 | Two clean second-slot reads but a stock span denial; no dispatch or paid HOST |
| Matched second completion-write B failure | 14,762 | Original inner outcome remains clean, with [20,0,20] committed; outward summary is false; no younger dispatch or old slot reuse |
| Matched third payload read media failure | 24,080 | Original service commits [8,0,8] before the media failure and pays one unsuccessful summary carrying both actual OKAY Bs, then the younger same-tag job runs and pays normally |
| Late stop after LO W | 7,323 | Already owned LO drains through AW and B; no fresh HI |
| Stop between setup words | 964 | One real paid setup word retained as an interrupted prefix |

The separate host fixture passed **6,498** checks in **53**
scenarios, not included in the **89,378** mounted checks. The proof
uses the unchanged P168 and P165 production logic, the installed client
library and both earlier installed libraries. It does not establish
a production device backend, PCIe, hardware memory permissions,
physical HBM, timing or reset recovery.

From a fresh configured build, opt in explicitly:

```sh
make -C sw/runtime dxa-transport-client
make -C sw/runtime dxa-transport-client-install DXA_TRANSPORT_INSTALLDIR=/absolute/private/prefix
```

Include `dxa_transport_client.h` and link the optional archives in order:
`libvortex-dxa-transport-client.a`, `libvortex-dxa-guarded-batch.a`, then
`libvortex-dxa-le128.a`. Default runtime linking and install are unchanged.

Run `make wave16-dxa-transport-client W16_VERILATOR=/absolute/path/to/verilator`
from a fresh out-of-tree RV64 `aigpu-b2-tile` build of the linked exact
configured source, with pinned Verilator 5.050.

Configured source: [`78ff0c1`](https://github.com/baabi-boo/AI-GPU/commit/78ff0c122de1e0909831e1c8e4547267a2e00f99).
[Exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-dxa-transport-client.json).
