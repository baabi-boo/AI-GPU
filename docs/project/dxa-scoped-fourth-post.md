# Scoped fourth POST and original host results

The optional RV64 B2 proof uses one stock split AXI-Lite writer. A typed
tail word is derived from the established generation, not an arbitrary
address or store from a caller. Independent AW and W transfers are
retained from the one accepted write, and their joint notification
does not pay the separate B record. The original CSR commits tail 512 on
the fourth high word, before its actual B is paid. The accepted upper POST
captures a complete aligned pair and rejects premature, stale, wrong-end,
and duplicate offers. Its separate held result must pay before the
registered scoped grant can open the already owed original host result.

Use the [measured source](https://github.com/baabi-boo/AI-GPU/commit/d42bd54a72a5a5f7ed4f345dadf838e31ae462d0) in a
separate configured RV64 `aigpu-b2-tile` build:

```sh
make wave16-dxa-scoped-fourth-post   W16_VERILATOR=/path/to/pinned/bin/verilator   W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

The healthy case actually pays and retires both original fourth jobs
at 448 and 512. An eager original receiver still cannot consume the raw
result through the withheld real HI B, held typed POST result, or its
payment edge. The following registered grant exposes the held original
result. With a genuine modeled second completion-write B error on
ticket 448, the POST itself succeeds and stock qualification reaches 512.
The original detailed result still reports the two selected CTAs' 20
committed bytes each, but neither fourth slot retires and no younger
job launches. It is not a CSR B or typed POST error.

The [receipt](evidence/b2-wave-16/w16-dxa-scoped-fourth-post.json) covers 920,661 checks over twelve mounted runs;
the two runs just described actively exercise this POST. The standalone
word encoder verifies full-width alignment and carries, including a
nonzero high word above 4 GiB and refusal at 64-bit overflow. Icarus
exercises seven real X/Z cases. Only selected Icarus assets are pinned
by the named harness; the six referenced VPI binaries are separately
recorded, not a complete dynamic dependency closure. No fifth
activation, default deployment, or physical qualification was measured.
