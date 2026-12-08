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
