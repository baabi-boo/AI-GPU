# Trusted whole-beat read/write grants at the HBM guard

This opt-in native port sits between one requester and one guard
client. A trusted binder installs or revokes one explicit read/write
window per port. Reset is closed. A valid grant has nonempty aligned
bounds in the physical aperture. The half-open window must contain
the request's entire 64-byte beat, not just the narrow AXI word or
enabled bytes carried inside it. This is a bound on this port, not
memory isolation from other ports or agents.

## Native acceptance and denial

For an admitted command, the leaf checks the declared permission
and the complete widened physical address interval before offering
a downstream guard request. A denied request returns an owned
error with its original op and tag and no downstream traffic.
Only permitted READ and WRITE reach the guard. No maintenance or
background operation is generated. A true accepted request and
matching result use the ordinary guarded transport contract;
wrong or early replies cannot settle that debt.

The old native response must actually be consumed before a
configuration is accepted. A configuration offer has priority once
idle; while a configuration receipt is held, new native traffic
remains blocked. The accepted receipt commits the new grant or
revocation. A malformed window or permission declaration fails
closed, rather than retaining a potentially broader old grant.
A separately bound peer need not drain while this port changes.

The validation boundary is the native port, not an upstream AXI
FIFO. An existing adapter can buffer addresses, retain an outer B
or R after a native result transfer, or resolve a zero-strobe
write without ever generating native traffic. Do not treat a grant
change as draining those queues or undoing an accepted operation.
Reset must coordinate the joined endpoints; local tags are not
protection from replay. There is no rollback or physical-device
claim.

## Reproduce

From a configured out-of-tree build:

```sh
make wave16-hbm3e-guarded-window W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-guarded-window.json) records **5,160 checks
in 268 cycles**. Two unchanged narrow AXI adapters drive the actual
shared guard and two modeled PHY lanes. The valid masked write is
committed only after its matched physical acknowledgment; actual
readback and the independent peer verify the backing contents.
Both an above-limit end and a wrapped end revoke an old grant
once the invalid-configuration receipt is consumed. Four compiled
negative controls exercise incorrect boundary, permission, and
configuration-response behavior. No physical-device behavior is claimed.
