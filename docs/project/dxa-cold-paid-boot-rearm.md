# Replay the cold source's paid second boot

The new optional owner observes the genuine first boot, accepted import,
and actual source retirement payment for the original ID and epoch.
An exact rearm proposal while the source report is held does not pay.
Even with the original source report ready to pay on that edge, the
rearm proposal waits until the earlier receipt is recorded. The existing
stock rearm wrapper also requires its independent drained guard/PHY scope.

After actual rearm, the second boot uses a new ID and a different guard tag
bank. The stock guard/controller and deterministic media model write and
verify three new beats. Both legacy boot-receipt observers stay tied to the
first boot only, so a successful second boot is not a second import
certificate. Neither stock allocation nor compute/result/destination
authority is reopened by this milestone.

In a clean out-of-tree RV64 `aigpu-b2-tile` configuration:

```sh
make -C hw
make wave16-dxa-paid-source-boot-rearm-owner W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-cold-paid-boot-rearm W16_VERILATOR=/path/to/verilator
```

The configured source was [`6ff3ea5`](https://github.com/baabi-boo/AI-GPU/commit/6ff3ea5c309f360c191fbbce7ea73bb18da879b2). All three accepted codec inputs
kept the original 64-byte output and close receipts, then paid a new boot
proof after eleven held samples. For each accepted case the exact early
rearm offer stayed blocked for all eleven held old source samples plus
its payment edge. The three wrong inputs produced no second boot through
their observed terminal boundary. Old source-only, lease-only, selectable
and default behaviors were replayed.

Separately, host diagnostics on the earlier recorded faulted RTL model
preserved a raw second-boot payment on its fault edge without qualifying
success or emitting payload. That negative control validates accounting;
it is not a current-model acceptance case or a hardware fault injection.
See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-paid-boot-rearm.json).
