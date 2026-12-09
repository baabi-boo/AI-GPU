# Reusable guarded export, verification and stock close

`VX_dxa_v2_guarded_kpair_export_service` moves the proven export and
verification wiring into one optionally selected production RTL component.
It instantiates the existing export owner, readback verifier and typed close
binder. No receipt or READY signal is recreated in the caller. The true
stock close payment and retained destination identity reach the existing
passive witness through private wires. Public close completion is a status,
not a new grant, source release, retry or hardware success signal.

The stock lane roles remain unchanged: 0 and 1 carry the original source,
2 carries the destination write, and 3 is reserved for the readback. Keep
the caller's memory fault input independent of service outputs. Existing
export lanes 0 through 2 report their original diagnostics; the separate
readback diagnostic covers its own window. Old interfaces and defaults are
unchanged. In the selected service, the inherited healthy MATCH still
closes both windows; its two new error-cleanup parameters are independently
off by default. This is not a default GPU configuration change.

The fresh mounted model replay matched all five P214 case outputs byte for
byte (44,177 checks across 4,450 cycles). A separate compiled profile held
the read-error option enabled but disabled just early write-media cleanup.
It matched the P213 early write-error output (9,025 checks, 882 cycles):
the original failed report was accepted, readback did not run, and the
write window did not close. This is a one-option comparison, not an
all-default hardware test. The original native binder and isolated generic
map checks also repeated. No whole-device mapping, timing, or physical
HBM claim follows from these results.

Replay at exact source [`16fe772`](https://github.com/baabi-boo/AI-GPU/commit/16fe772a2528d291f682d65af1f802803950032c) in a separate RV64 B2 tile build:

```sh
make wave16-dxa-guarded-export-service W16_VERILATOR=/path/to/verilator
make wave16-dxa-guarded-export-service-media-off W16_VERILATOR=/path/to/verilator
make wave16-dxa-paid-write-media-close-binder W16_VERILATOR=/path/to/verilator W16_BMAP_YOSYS=/path/to/yosys
```

See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-guarded-export-service.json) for exact compilation and
output identities. Replay older mounted profiles at their measured sources.
