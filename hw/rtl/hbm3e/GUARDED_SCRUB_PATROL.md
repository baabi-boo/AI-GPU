# Finite guarded HBM repair patrol

This optional service starts only on a trusted run command. It walks
one caller-authorized, aligned, nonwrapping half-open physical byte
range and makes at most the specified number of attempts. The
unchanged one-use permit port accepts each exact beat before any
real SCRUB, so only one repair can be owed at a time.

The active cycle budget includes time spent paused, yielding or
waiting for a real result. It limits new work and cannot make HBM
complete: a run may remain busy while an already-owned reply is
outstanding. The same applies to stop. No committed repair is
aborted and no result is invented. A permit armed before a new
command is offered can be explicitly revoked at the unchanged
permit port; a valid offer that is already held must instead finish.
Trusted foreground pressure and the quiet gap prevent new
reservations without revoking any operation already owed.

Attempts count actual foreground scrub command acceptance. A clean
or repaired result advances the cursor only after its real matched
receipt. A media error retains the first unconfirmed address and
ends the run. The independent ordinary clients still use the shared
guard and may progress on other beats during a repair. No background
policy runs by default, and no scrub policy can outrun actual
memory acknowledgments. The service offers no coherent stock
integration, performance/power guarantee, firmware policy,
recovery or physical-device qualification.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-hbm3e-guarded-scrub-patrol W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol.json) records **2,239 checks
in 270 cycles**, six runs, one ordinary full-beat AXI read, nine native
transactions and two acknowledged whole-beat repairs. The true
uncorrectable result is produced from persistent corrupted
SECDED contents, not an injected PHY transport error. No new
work can be started by a timer without an explicit run request.
