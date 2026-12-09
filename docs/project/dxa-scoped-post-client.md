# Reusable scoped C++ POST client

The [experimental C++17 client](../../sw/runtime/include/experimental/dxa_scoped_post_client.h)
uses one fixed, two-slot session. It accepts a settled prior allocation,
a matching paid original activation plus the actual committed activation
event, an independently observed live successor, and both checked intake
payments. The caller continues to own rotation, metadata seeds, and
intake. It submits only the retained scoped POST, after independently
sampling stock READY with its VALID low. A successful typed result is
not a host grant. The trusted adapter must observe the separate live
registered grant before consuming the original detailed result. The
client reconciles the same pre-edge payment and the actual
stock queue retirement event and immediate frontier. A separately sampled
original retire offer marked nonreusable can preserve an exact paid
no-retirement observation; absence by itself is not that witness.
A later matching tail cannot replace a missing retirement edge.

Use the [measured checkout](https://github.com/baabi-boo/AI-GPU/commit/33bf71bfb73a4eb9aa1a111b0da2a239461f3d5f)
in a separate configured RV64 `aigpu-b2-tile` build:

```sh
make wave16-dxa-scoped-post-client   W16_VERILATOR=/path/to/pinned/bin/verilator   W16_P195_IVERILOG=/path/to/pinned/bin/iverilog
```

The [receipt](evidence/b2-wave-16/w16-dxa-scoped-post-client.json) covers 920,691 modeled checks over twelve runs.
Two actively exercise the reusable actor. The healthy case pays the
original fourth results and observes actual retirements at 448 and 512.
In the true original second completion-write B failure for ticket 448,
the separate POST succeeded; the actor preserves the original detailed
committed service (20 bytes on each selected CTA) and verified absence
of a retirement. No younger job is launched. The stock and qualified
tails remain 512; the retired and sealed tails remain 384. The other ten modes
replay inherited routes without the new actor.

Separate optimized strict and UBSan C++ runs each cover 432
checks over 24 cases. Those include wider ticket geometry,
missing commitment, actual late external debt after a local stop,
impossible zero or unequal successful CTA writes, and a clean paid
result with an authenticated nonreusable observation. That last clean
case is standalone only; the mounted negative is the real original
completion B error. Two separate standalone inverse controls fail
when the successful byte-shape rule or the nonreusable witness is
removed. The inherited word-encoder fixtures are separate. Icarus VPI
identities are recorded from its compiled fixture, not described as a
complete tool dependency closure. No default runtime deployment, fifth
activation, or physical qualification is claimed.
