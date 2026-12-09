# Typed warm DXA host client

This C++17 session covers one optional modeled replacement of the protected
descriptor page and two jobs. It does not change the existing fixed P169
client, the default backend, runtime configuration, or wire formats. Use
`dxa_warm_client.h` with the optional runtime source and existing LE128,
guarded batch and transport client sources. From the exact measured P188
checkout [`99bf4f8`](https://github.com/baabi-boo/AI-GPU/commit/99bf4f819ed66a3146767f7a7716387a3ca35787), a clean separate RV64 B2 build can run `make wave16-dxa-warm-client W16_VERILATOR=/path/to/pinned/bin/verilator`.
The [measured receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-warm-client.json) binds the three
actual mounted processes to [`99bf4f8`](https://github.com/baabi-boo/AI-GPU/commit/99bf4f819ed66a3146767f7a7716387a3ca35787).

The prior completed cold client is not enough on its own. Preparation needs
both actual clean paid completions, their matched staged identities, the
old paid boot, the old active page configuration, and the old queue's
verified empty frontier at ticket 128. The regular client overload reads
those typed receipts from the existing cold client. The mounted driver uses
a separate same-board adapter populated only by true accepted stock cold
boot, ingest and host completions; it does not send the P169 packed cold
transport protocol. No input snapshot establishes authority to program a
device or a payload aperture. Unlike the earlier P187 proof that rotated while
cold host results were held, this client starts rotation only after both
cold jobs have actually retired.

The session encodes and owns both LE128 records before the first offer.
It does not copy customer payload buffers; the trusted transport owns those
independently. It admits the exact next page version and keeps full job
identities separate. Once an offer is presented, accept it only at a true
handshake with matching type and content. A newly presented seed must
already see the original independently ready sink. The client does not
take a lower B or a visible unaccepted receipt as success.

After paid activation, observe the actual new page and reader grant before
staging. Each checked ingest receipt is paid separately. After the paid
POST report, observe the actual registered host release before accepting
any original job completion. Each retirement observation must be sampled immediately after its matching
payment, before the stock queue can book new dispatch debt. The first
witness retains the younger slot; only the second is an empty frontier. A
matching host transport failure preserves
the detailed original result but does not earn retirement. Later transport
loss stops new offers while keeping any already exposed offer and real
accepted obligations attributable. A paid matching protocol or transport
failure can still close the booked rotate if the next exposed seed never
took; the same immutable unaccepted offer stays observable through the
client API, but it earns no write or new authority. This does not promise progress through
a missing response, retry, rollback, or any hardware behavior.

| Measured host behavior | Healthy | Reload write error | First warm completion-write error |
| --- | ---: | ---: | ---: |
| Actual typed warm offers accepted | 8 | 4 | 8 |
| Actual checked warm stage receipts paid | 2 | 0 | 2 |
| Original warm host results paid | 2 | 0 | 1 |
| Warm retirements actually seen | 2 | 0 | 0 |

The strict optimized and UBSan host-only suites each passed 721
checks across 15 cases. Those fixtures validate host behavior, not stock device
events. The separate three mounted processes passed 104,811 checks using
the same production client against unchanged stock modeled RTL.
