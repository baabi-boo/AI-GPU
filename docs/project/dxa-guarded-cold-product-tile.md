# Optional guarded cold K-pair product tile

The tracked tile composes the actual stock five-client guard, cold
provider, checked import admission, one-shot stock TMEM endpoint, and
verified export service. The fixed source aperture is [0x240, 0x300);
the fixed destination is [0x300, 0x340). The original typed replies
still carry their actual identities. No external guard request, stock
allocator request, or fabricated paid close witness is part of this
interface. The existing component interfaces and normal defaults
are not changed.

The optional tile exposes the original host boot, setup, import, compute,
authorization, export and verify handshakes and the native two-channel
PHY boundary. Internal test-only stage permits are all tied high.
A host pays the boot report before waiting for source-open, pays
setup before the lease opens, and pays an eligible verify report before
the older write scope can close. With early write-media cleanup enabled,
the original failed export report pays instead, without a verifier
transaction. Live authority and closure are observations, not alternate
ways to accept an original report.

The standalone product top passed strict lint with 102 declared
HDL sources and no testboard. The mounted six-case replay passed
62,597 checks over 4,704 cycles, including genuine public receipt
holds and 17 to 65 held PHY channel samples per case. These are
samples, not a count of distinct commands. The checker verifies
actual held command op, bank, row, column, token, and WRITE data
where applicable. The mounted profile enables both error-cleanup
options, which remain independently off by default at the tile
boundary.

The original cold and destination media failures remain separate.
When the third boot READ fails the three installed source cells and
the valid local setup stay in place, but no import or downstream
work is admitted. The successful modes retain the earlier true
payments and closures without the former synthetic internal
stalls. A separate replay of the unchanged cold admission gate
also passed. These are optional model results, not default GPU
routing, physical PHY, timing, throughput, or whole-tile synthesis.

Replay at [`99ef999`](https://github.com/baabi-boo/AI-GPU/commit/99ef999ab64ea56b899adc76a2eee5f45659ab5e) in a separate configured RV64 B2 tile build:

```sh
make wave16-dxa-guarded-cold-product-tile W16_VERILATOR=/path/to/verilator
```

The [machine-readable receipt](evidence/b2-wave-16/w16-dxa-guarded-cold-product-tile.json) records the exact source
and actual compile/run evidence. Replay older hold-rich profiles
at their measured source.
