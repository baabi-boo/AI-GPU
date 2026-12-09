# Bounded background patrol in the mounted logical-RS path

This optional profile adds a timed span owner to the existing P91/P92
logical-RS correction and stock AXI path. It does not alter the
underlying AXI, guard, syndrome, corrective-write, or PHY logic.
The owner accepts a trusted ARM only after the declared RS format is
actually mounted. An ARM specifies an increasing, nonzero epoch,
a nonzero interval, and a finite authorized number of rounds.

This profile uses three aligned beats in [0x80004040, 0x80004100).
The three lanes share the existing exact span completion report.
Each new RUN gets its own tag; this profile refuses tag wrap before
coordinated reset. RUN is not issued before the interval matures.
After a qualified healthy DONE, the next interval begins only when
the original report is actually paid. Time spent doing or reporting
the old work does not accrue a backlog or trigger catch-up RUNs.

A matching disable wins if it pays on the expiry edge and an older
RUN is not already exposed. An actually sampled stalled RUN stays
stable through a later disable or fault. If a new lower fault becomes
visible at the maturity edge, it blocks that as-yet unexposed offer.
An old actual stock span or result is not retracted. A settled
time or media error stops future rounds; retry needs a new explicit
higher-epoch authorization. A hard protocol fault can require a
coordinated reset and is not cleared by an ARM. Ordinary AXI behavior
remains stock and is not gated by this maintenance owner.

The public round is the actual original stock span receipt, qualified
with the authorized epoch and index, not a synthesized successful
receipt. Lane fields are meaningful only with round VALID. Progress
on another lane does not let a same-beat read pass an outstanding
correction. The accepted native corrective WRITE response releases its
matching guard reservation; later SCRUB or public result payment is
not that release edge. This is bounded modeled policy; it does not
claim physical Chipkill, service latency, silicon qualification or
unbounded automatic recovery.

Configure an out-of-tree `aigpu-b2-tile`, XLEN=64 build with pinned
Verilator 5.050. Use `make wave16-hbm3e-rs-autonomous-unit` to check
the owner pin contract and `make wave16-hbm3e-rs-autonomous-patrol`
for the mounted model. Set `W16_VERILATOR` to its executable and
`W16_P141_VERILATOR_ROOT` when the toolkit is not adjacent.
The named model derives the original source-bound P91/P92 product and
retains its actual frontend and run receipts.
