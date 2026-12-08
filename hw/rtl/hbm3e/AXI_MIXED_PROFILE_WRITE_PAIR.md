# Bounded mixed-profile original write ownership

The opt-in mounted RS1 model can accept one original AW for each of its
two existing write engines. A single public W stream pays data in original
AW acceptance order. This keeps the existing bulk and aligned 64-bit
validation, physical model, guarded paths, and read reservations intact.
It does not enable arbitrary AXI profiles or change any default wiring.

* A real public/private AW handshake reserves a profile and its whole ID,
  and appends its profile to the two-entry W-order FIFO. A younger profile
  cannot take W just because its original engine is ready first. The
  public strobes, data and LAST are forwarded unchanged. W retires one
  credit only on the true W handshake; the FIFO pops at LEN+1, not a
  producer's early LAST. The original engine still vets malformed LAST.
* Finishing W does not retire the owner. Its full ID remains reserved until
  its matching original B is accepted. A distinct ID can pay B
  ahead of the older AW's B, and a real offered B stays selected under
  backpressure if the other B arrives later. An equal full ID cannot
  reacquire on the edge that accepts the old B, even with the other
  profile otherwise ready. Accepted old transfers are not rolled back.
* B is eligible only for its original live profile and full ID, after all
  declared W records paid. The separate unit tests used malformed private
  head timing to demonstrate that an earlier refused B cannot later earn
  credit once legitimate W, or a previously offered AW followed by W, pays.
  An unrelated valid original B can still retire. Fresh addresses close
  on a live/sticky refusal. The attached old engines promise stable B under
  backpressure: loss of held validity or exact BID eligibility parks the
  selected route; a BRESP-only mutation on the same BID violates the hold
  assertion, not a separate datapath quarantine. None of this is a
  recovery protocol for an arbitrary broken provider or equal-tag replay.

## Modeled evidence

The [bounded two-write host path](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-write-pair-top.json) passed
**25,240** checks across two modeled cases. In the
**23,508**-check mounted case, one real bulk AW and one real
scalar AW with distinct full IDs were live together. The second bulk W
stayed with the older AW for eight forced wait samples, despite genuine
scalar W readiness, and through the observed first bulk WRITE return
sample. The older bulk W paid before the scalar W.

The younger scalar masked write reached its matching modeled memory
completion and offered its original B while the earlier bulk WRITE on
another modeled lane was still owed. A scalar readback paid under that
held B and older WRITE debt. Returning the bulk WRITE made both original
Bs eligible; the held scalar B stayed selected for eight samples and was
accepted first. A new scalar AW with the same full ID as the live bulk B
was refused through that B's acceptance edge, then took on a later edge.
The modeled backing saw 11 READs and three WRITEs. Actual readbacks
verified both bulk beats and all untouched bytes of the masked scalar
beat. The **1,732**-check wrong-first declaration admitted no
demand while all four modeled lanes refreshed. Separately, the writer
unit had three invocations; its malformed private-head checks did not
contribute mounted evidence.

This qualification covers the tested distinct modeled stripes and existing
host profiles only. It does not measure physical bandwidth or latency,
qualify production silicon, exercise new active span work, add host
coherence or replay protection, or enable this path by default.


```sh
make wave16-hbm3e-axi-banked-guarded-rs-span-mixed-write-pair-top W16_VERILATOR=/path/to/verilator
```
