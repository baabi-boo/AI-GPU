# Replay the cold job's paid tensor-memory lease close

The optional profile observes the actual accepted prepare, import and
compute identities, then the original paid result for that same job.
A distinct logical terminal handshake releases old publication, result
access and routing authority while the original allocation still exists.
The independent stock allocation close starts only after that terminal
take. It requires actual DEALLOC followed by a separate empty QUERY.
The typed close report is a separate payment, not a property inferred
from readiness or the earlier result payload.

In a clean out-of-tree RV64 `aigpu-b2-tile` configuration:

```sh
make -C hw
make wave16-dxa-paid-result-lease-owner W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-paid-lease-retire W16_VERILATOR=/path/to/verilator
```

The configured source was [`371f736`](https://github.com/baabi-boo/AI-GPU/commit/371f736bfd818bad414bd30460c494c7c29a0d05). The gzip, LZ4 and Snappy inputs
produced the same prior 64-byte result; each separate close was held for
eleven samples and returned both stock receipt bits with the same original
setup ID and result epoch/descriptor. The original allocation stayed live
for all eleven held samples of the original host result and on its payment
edge. It was already closed when the separate close report appeared.
Rejected imports left the original allocation live and exposed no close
or result bytes through the observed import-failure boundary. A separate
run ended at the original result payment: the close did not pay and the
host reported a close timeout. The earlier default and selectable
simulator configurations were replayed separately with the new option
off. Their prior outcomes did not change.

This retires the old one-shot job's tensor-memory lease. It does not
restart the cold source, qualify clearing old memory contents, or
measure physical memory, device timing or throughput.
See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-paid-result-lease-retire.json).
