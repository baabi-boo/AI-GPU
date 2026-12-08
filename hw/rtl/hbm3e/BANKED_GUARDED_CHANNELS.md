# Opt-in lane-partitioned guarded HBM

The existing shared guard holds one native request stable until the
controller accepts it. If the chosen lane is stalled, that one held
offer can prevent the shared guard from presenting eligible work to
a different lane. The banked topology is an opt-in way to remove
that common dispatch dependency between unrelated clients. It does
not replace or change the current shared guard, default route,
or its 2-channel fixtures.

Two or four physical lanes each use one unmodified single-channel
guard, controller, scheduler and ECC path. The low lane bits of the
public beat choose the existing child. The remaining bits are exactly
its local bank, row and column beat number. The mapping is one-to-one:
equal local beats on distinct lanes represent different full physical
beats. All accesses to the same full beat still reach one guard and
retain its write-mask, RMW and scrub ownership.

Each logical client has a small bounded table of live requests and a
held outward request. A request accepts one external tag and operation;
the corresponding child acceptance and true return are separate debts.
A receipt belongs to that client, lane, operation and tag. The selected
client response stays on the same child through backpressure. The
actual host handshake releases the corresponding tag and advances the
response selection order. One client's tag cannot alias another of its
pending tags on a different lane. Different clients may use equal tags.
Physical controller tokens are lane-local and do not replace these
client-side identities.

A stalled client can still hold its own current request; this wrapper
does not promise work bypass inside one ready/valid stream. Independent
clients can feed separate eligible lane instances despite a held offer
or return on another lane. A controller and its PHY timing are still
modeled, not physically measured. The banked wrapper is not a new
vendor timing, raw AXI, fully coherent, bandwidth, or reset/recovery
qualification.

## Configured model verification

The [banked guarded HBM wrapper](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-banked-guarded.json) passed **1,909 checks**.
Three peer lanes completed actual work while lane zero's physical
read command was held, and again while its accepted read still
owed a physical return. Peer lanes accepted three refresh commands
in each modeled stall. A same-client duplicate tag remained blocked through a
nine-cycle host response hold; a separate real masked write
preserved the unselected bytes on readback.

```sh
make wave16-hbm3e-banked-guarded W16_VERILATOR=/path/to/verilator \
  W16_HBM3E_BANKED_GUARDED_YOSYS=/path/to/oss-cad-suite/bin/yosys
```

Both lane widths elaborate and lint without Verilator warnings. The
four-lane router has a separate generic Yosys/Slang synthesis check;
there is no full-top netlist or PPA claim. The four-lane fixture does
not fill lane zero's native controller slots, and does not prove the
saturated native-offer case simply by holding its PHY signals. The exact
same-address sequence is governed by each lane guard's accepted order,
not a new global ordering rule for unrelated public submissions.
This run does not contend two different live tags for one client or
separately qualify tag reuse on the same edge as its original host
acceptance. It uses healthy modeled responses; media, overdue refresh,
and arbitrary foreign return handling are outside the measured scope.
