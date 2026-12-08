# Banked guarded SECDED patrol service

This opt-in service combines four independently routed guarded HBM
lanes with one existing finite scrub patrol per lane. Each trusted
run supplies a local byte interval and attempt/time limits. The
local physical beat is exactly 24 bits; the complete guarded beat
appends the two-bit lane number. This preserves one lane guard for
every foreground access and scrub to the same complete beat.

Foreground clients use ordinary READ/WRITE service. A different
fixed maintenance client submits each lane's SCRUB requests through
the same guard table. The patrol sees foreground offers mapped to
its own lane plus the trusted busy hint for that lane. Those signals
can defer new maintenance; they do not certify global idleness and
do not cancel an already offered or owed operation. Timers and typed
responses stay owned by their individual patrols.

The preexisting SECDED controller identifies clean, corrected and
uncorrectable reads. A correctable scrub that really rewrites data
may advance the repaired count only after its matching full
physical WRITE acknowledgment. A genuine terminal media error does
not create a replacement credit or imply a retry or rollback. The
guard's same-beat ownership still orders an independently admitted
foreground operation against the maintenance sequence.

This endpoint assumes trusted already-provisioned SECDED backing.
It does not discover a media layout, extend RS/codeword correction,
supply a complete scrub service for arbitrary format/device, change
the coherent/default route, or measure a real PHY. Lane errors and
refresh status remain distinguishable; no new unconditional global
cancellation or idle fence is implied.

## Configured modeled evidence

The [banked SECDED patrol service](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-banked-secded-patrol-service.json) passed **2,251 checks**.
Two opted-in patrols corrected and rewrote real modeled codewords
through separate guards. One genuine uncorrectable read produced a
typed failure and no rewrite. A younger same-beat foreground read
was admitted by its lane guard but did not issue natively until the
matching repair write completed. The peer repair and clean readback
completed while that write return was still owed.

```sh
make wave16-hbm3e-banked-guarded-secded-patrol-service W16_VERILATOR=/path/to/verilator
```

The chosen local busy hint actually deferred lane-one maintenance;
the raw foreground-mask wiring was observed separately, not credited
with an independent refused fresh reservation in this fixture.
This model-ready proof is neither an all-lanes idle fence nor
physical memory-device certification.
