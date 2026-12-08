# Staged gzip input for the stock-pair im2col path

The preparation service and the stock pair share one trusted
guarded memory path. The service owns a disjoint, fixed 128-byte
scratch slot and a separate descriptor slot. The caller cannot
supply a flag stating that a store has already happened. The
stock pair receives a raw im2col bind only after the matching
gzip service actually pays both full modeled writes and the
service checks the captured preparation result.

The exact scratch window, not a larger reservation, bounds the
stock descriptor's payload. Source byte counts, scratch and
descriptor geometry, and identity are validated before any
offer. The stock descriptor fetcher's physical span checks still
apply. A normal pair completion is the stock pair's original
raw and member result, not a synthetic preparation result.

A genuine second-write failure can leave only a truthful 64-byte
acknowledged prefix. That result cannot launch the stock pair or
permit fresh scratch work. Once a group is launched, accepting
the public result alone does not release the scratch. Both
original tagged actor drains and the actual matching group
retirement must occur before the wrapper can release it.

At a boundary where none of the six physical clients can owe a
return, an accepted unexpected PHY completion or an unowned board
drain certificate must block a new grant or scratch release on
that edge. The wrapper does not retract an offer that was already
presented and held. Such old work may settle or remain parked;
it cannot authorize reuse after the fault. Registered quarantine
is distinct from the same-edge admission gate.

External stock instruction/data and board ownership obligations
are unchanged. This is a new optional pre-silicon composition,
not a replacement for the stock boot pool, a default/coherent
route, a rollback promise, or a device qualification.

## Configured modeled evidence

The [gzip128-to-stock im2col service](../../../../docs/project/evidence/b2-wave-16/w16-dxa-gzip128-stock-pair-im2col-service.json) passed **40,120**
checks on its success path and **15,158** on an independent
matched upper-write-error run. The stock pair did not start until
the exact 128-byte scratch store was acknowledged and checked.
It used real im2col source reads and committed 48 bytes to stock LMEM
in each selected CTA (slots 0 and 2). Each role executed one checked
stock LMEM load after its own wake.
Scratch was released after the original group result and native
retirement. On upper-write failure the modeled lower 64-byte
prefix remained, and no stock launch or scratch release occurred.

```sh
make wave16-dxa-gzip128-stock-pair-im2col-service W16_VERILATOR=/path/to/verilator
```

The modeled upper beat was not updated on the failed case. That
observation is not a rollback or physical memory guarantee. The
stock instruction and ordinary memory buses were serviced by the
test board, while the gzip, scratch, metadata and tensor work used
the instance's guarded HBM path.
