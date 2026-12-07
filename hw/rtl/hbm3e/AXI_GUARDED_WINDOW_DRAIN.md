# Drain accepted AXI traffic before changing an HBM grant

The optional full-width AXI service joins the unchanged masked AXI
adapter to the [native guarded window](GUARDED_WINDOW_PORT.md).
The native window protects each whole beat; it does not establish
that the host has consumed a B or R response.

The service starts with host address admission closed. A trusted
configuration request can queue while accepted traffic is live and
wins over new AW/AR on its acceptance edge. The old AXI adapter
keeps accepting W owed by a true AW up to the declared length and
owns the existing WLAST checks. Old B and R are not gated. Only
the matching accepted B or final R clears its corresponding debt.

Only after both debts clear does the request reach the native
window. The outer configuration result and the real P31 result use
one shared acceptance edge; holding it keeps new accesses closed.
A successful install opens on the following cycle. Revocation or
an invalid declaration leaves it closed. A producer that never
finishes an accepted exchange can keep the local drain pending.

This is not an upstream queue flush, owner switch or all-burst
address precheck. The trusted context determines whether a still
unaccepted upstream address is eligible under a later grant. The
legacy adapter may complete allowed zero-strobe operations locally;
no guard traffic is then implied. No default route, cache fence,
rollback, complete AXI compliance or physical result is claimed.

## Reproduce

```sh
make wave16-hbm3e-axi-guarded-window-drain W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-guarded-window-drain.json) records **2,090 checks
in 128 cycles**. The three old R beats come from a genuine locally
rejected AXI burst, not HBM reads. The old masked write did use the
actual modeled read-modify-write path. The independent peer completed
before its real write acknowledgment; after accepted reconfiguration
the permitted new read returned the actually stored data, and a
nonzero new write failed the read-only permission without guard traffic.
