# Stock origin-qualified guarded import

The optional `REQUIRE_IMPORT_WRITE_ORIGIN` mode adds a stock provenance
condition to the already-owned import row. It does not replace any stock
write, ACK, address, geometry, or data check. A raw bank commit is counted
only when its captured source matches the fixed warp and the current row's
accepted store tag. The parallel provenance bus follows the same registered
route as the raw bank commit; result writes cannot supply import evidence.

This stock token is not an epoch. The accepted import descriptor retains its
epoch separately. A missing, foreign, conflicting or orphan origin blocks
publication. A failed attribution does not undo the actual SRAM write or imply
automatic retry, secure clearing, or physical validation.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-tmem-import-write-origin-owner W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-import-write-origin W16_VERILATOR=/path/to/verilator
```

The isolated owner checks include same-data and same-address negative cases
that vary the ownership sideband. The fixture supplies later exact mirrors
only to prove that the earlier invalid one did not count. The route fixture
checks the lower and upper import tags and excludes the result store tag.
The mounted replay uses real stock allocation, memory/guard and importer RTL
with modeled external PHY media. It verifies the first job and preserves the
second-boot and second-lease behavior; it does not admit a second import or
second job. Earlier digest-bound recipes are replayed at their own linked
source, not against rewritten hash expectations.

The named source is [`3222050`](https://github.com/baabi-boo/AI-GPU/commit/322205018eefb80893e538c25bf3ab5040f453bb). A separate local test-only control
disabled the stock origin export while leaving the importer requirement on.
All three otherwise valid gzip/LZ4/Snappy vectors withheld the result and
timed out with undrained debt at 20,000 cycles. This fails closed; it does not
show cleanup, rollback, or that no TMEM writes occurred. See the
[machine-readable evidence](evidence/b2-wave-16/w16-dxa-stock-origin-qualified-import.json).
