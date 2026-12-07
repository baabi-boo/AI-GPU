# A guarded memory provider for the private RV64 CTA mailbox

This optional composition connects the [private mailbox](RV64_CTA_MAILBOX.md)
to the existing [guarded descriptor service](GUARDED_DESCRIPTOR_SERVICE.md).
A trusted external binder joins the real stock core/KMU admission to a
single resident context and retains its physical grants. An actual
program claim must transfer before the descriptor publisher starts.
The CPU may not change the physical windows by writing its mailbox.

Two real guarded metadata writes and their acknowledgments precede
fetch. The actual payload client then reads the configured data and
commits it through the stock bank port. The per-CTA event pays its
own obligation, independent of the firmware acknowledgment. The
mailbox result and actual matching service terminal transfer
together. The original publication, fetch, CTA outcome and prefix
counts remain independently visible in the held outward result.

The CPU's ordinary posted ACK writes only its sequence, after real
result-bearing loads. The mailbox retains the captured typed
status and count on its provider sideband. The old stock core
and its transport must drain before the separate host result
can retire and the bound allocation can be reused.

## Reproduce

```sh
make wave16-dxa-rv64-guarded-cta-service W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-service.json) records **17,369 checks
in 958 cycles**. A genuine stock RV64 program loaded the completed
8-byte LMEM record and stored its independently expected result.
A second job retained its actual first four-byte bank write, then
saw a real matched modeled PHY payload-read error. The kernel
stored the typed count and error and did not issue a local load.
The final actual stock row readback confirms that new prefix and
the previous high word. All this is within one private serialized
core and modeled guarded backend. Ordinary CPU instruction and
output ports use a separate model; no shared CPU/HBM coherence,
default dispatch or physical qualification is claimed.
