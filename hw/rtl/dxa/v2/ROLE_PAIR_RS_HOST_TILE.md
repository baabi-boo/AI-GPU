# Optional host upload into the stock RV64 tensor pair

The protected P95 upload is connected to two existing stock RV64
tensor endpoints through the frozen P66 role-pair tile. External
job acceptance, real source loan acceptance and actual stock bind
must coincide. A pending old instruction/data or DCR obligation
cannot be withdrawn to get the new job started. Job metadata and
route ownership are held independently under backpressure.

Both stock descriptor and payload routes use the existing mounted
four-lane guarded RS memory. The checked 25-bit stock keys are
zero-extended only within a fixed low-half reservation. Existing host
and scalar offset/address checks and the upload and metadata write
protection are retained. A scalar metadata read observes real storage,
not a snapshot or stock completion certificate.

Only an accepted original successful stock result and actual paired
owner/retirement closure can permit a later exact P95 release.
A real unsuccessful original result remains visible; historical
upload acknowledgments are not erased by that result and do not mean
the tensor succeeded. Late relevant faults preserve any already
exposed transaction but cannot permit protected source reuse.
The implementation is opt-in; it does not change default/coherent
routing or establish physical HBM, FPGA or silicon qualification.

## Configured modeled evidence

The [protected upload to two stock tensor cores](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-tile.json) passed
**46,875** mounted checks. The original accepted host B and a real lower
WRITE were prerequisites for the loan; an older DCR flush blocked joint
acceptance until the real matching transport returned. Two genuine metadata
writes and two reads preceded the stock payload. A scalar audit and bulk peer
read completed while the first actual payload return was held. The exact
48-byte decode was checked across six bank writes for each stock consumer.
Each role executed WAIT and TXBAR, woke, and issued one checked architectural
load. The unchanged original result and both tagged drains led to retirement,
followed by a separate checked loan release. A first payload
read failure passed **24,602** checks without producing a useful
prefix or authorizing release; no rollback is implied. The rejected-first
format passed **1,530** checks without accepting a job or data while
all four modeled lanes refreshed.

The integration is opt-in, and the stock and mounted memory front ends are checked against their pinned inputs. Model results do not establish physical HBM, throughput, ASIC or FPGA closure, a default route, or a routed P2 memory path.

```sh
make wave16-dxa-rv64-guarded-role-pair-rs-host-tile W16_VERILATOR=/path/to/verilator
```
