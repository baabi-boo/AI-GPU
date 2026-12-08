# Paid stock DXA execution-abort tombstone (P121)

This optional stock profile records a typed outcome for two already-drained
executions after a qualified original failed transfer. The original group and
source leases intentionally remain live and fenced. This is not normal group
retirement, release of physical resources or source, or recovery of the job.

## Order and exact authority

1. The original unsuccessful stock host record actually transfers and the
   original paired stock service enters its private failed state. A raw host
   offer or routine protocol fault cannot book this path. The retained exact
   P120 ticket identifies the paid group, and the real selected c6 snapshot
   records a matching modeled READ error.
2. Both original P120 state-only result handshakes separately take with exact
   physical role, lease epoch, private sequence, reserved slot, phase, and
   original committed-prefix fields. The mounted `p120_result_allow` pin is
   a stall permission, not a claim of payment; the actual accepted events
   are `p121_discard_result_fire`.
3. The new owner presents one held abort offer. Both selected endpoints
   independently match the current drained/tombstoned path's exact eligibility,
   and the physical/control/source-route checks must still pass at the real
   common acceptance. A current PHY completion conservatively suppresses
   this optional abort edge; physical traffic itself is not gated by the abort.
   A relevant hard transport fault also fences the path, without using expected
   failure quarantine as if it were a generic protocol fault.
4. The paired apply transitions both actual failed role records, in one common
   edge, to explicit aborted-execution tombstones. After observing both registered
   endpoint outcomes, a separate exact typed acknowledgment can settle the new
   owner. The outward result holds independently until accepted. A fault between
   apply and receipt can still park the acknowledgment; the profile does not
   claim arbitrary recovery or mandatory post-fault receipt delivery.

The selected loan, guarded snapshot, original group lease, barrier phase and
committed LMEM prefix are not reclaimed or reset by this operation. No original
WAIT/TXBAR, ordinary group retire, or fresh stock launch is generated. Known
healthy behavior, the normal P120 profile and default configurations are unchanged.

## Verification

Run the exact four-mode build from a configured out-of-tree setup:
`make wave16-dxa-stock-abort-tombstone W16_VERILATOR=/path/to/verilator`.
The [release evidence](../../../../docs/project/evidence/b2-wave-16/w16-dxa-stock-abort-tombstone.json)
also binds independent modeled pins, the separate selected lane late-PHY
probe, and compiled causal controls. The late probe accepted an unowned
completion only for diagnosis and observed the whole abort fence hold.
It did not pay legitimate memory debt and does not separate the causal
effects of the current-completion veto and the latched diagnostic.
