# Replay the paid cold-source retirement

The optional source fence associates the original accepted boot receipt with
the original accepted import. The source stays open through the actual paid
stock lease close. Only then can the separately typed source report be
offered. The source loses live admission while its original, historical
prepared certificate remains visible at the fence. Its boot ID and recorded import epoch
stay stable while the consumer holds the independent receipt.

Source retirement waits for quiet guard request and response pins, no accepted native debt,
and no offered PHY data request or completion head. A stalled data offer
does not look idle just because it did not pay. The focused model covers
wrong boot ID and wrong job epoch independently. The current mounted input
profile chooses the same numeric ID for boot and import, so that independence
is checked at the source fence rather than inferred from the codec replay.

In a clean out-of-tree RV64 `aigpu-b2-tile` configuration:

```sh
make -C hw
make wave16-dxa-paid-cold-source-retire-unit W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
make wave16-dxa-guarded-cold-paid-source-retire W16_VERILATOR=/path/to/verilator
```

The configured source was [`a6ca0e7`](https://github.com/baabi-boo/AI-GPU/commit/a6ca0e77a4cb36f0f7efafb487f90c98369ae0f9). The gzip, LZ4 and Snappy results
preserved their 64-byte output and the original stock lease receipt. The
separate source close was held for eleven samples before acceptance. The
three rejected inputs did not expose source close through their observed
import terminal. The budget control stopped after the lease receipt paid
and reported source-retirement timeout, not a successful source receipt.
The earlier lease-only, selectable and default trajectories were replayed.

This is logical termination of the old source claim with modeled stock
transport. It does not renew a source, erase HBM contents, start a second
cold job, or qualify hardware. See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-paid-source-retirement.json).
