# Private native RV64 guarded ordinary D memory

This is one bounded **uncached** ordinary D-side endpoint. It accepts the
native per-port stock word and emits at most one outstanding operation to a
dedicated client of the unchanged HBM beat guard. I-cache and control remain
separate. This is not a cache, coherent fabric, socket default, or physical
HBM qualification.

- Configure a nonempty 64-byte-aligned physical `[WINDOW_BASE, WINDOW_END)`.
  The complete beat must fit before truncating its address. The trusted
  integrator must keep the grant disjoint from other owning windows and
  outside writers, and must send accesses to those physical beats through
  the same guard. The common guard alone owns the masked-write RMW. This
  endpoint adds no cross-request atomicity, snapshot or replay guarantee.
- Ordinary native reads and writes preserve the physical input port and the
  complete opaque stock tag. Nonzero stores shift the original byte enables
  to their selected word in the beat. A zero-mask in-window store is a local
  no-op, not a reported physical commit. Read returns contain only that
  original native word. A posted store never receives a native D reply.
- The only control token here is the exact cache-flush DCR read-like token:
  address/data zero, flush-only attribute, original packed tag value 1
  including its selector, and byte enable either zero or one. It completes
  locally behind accepted older media/upper debts and already visible
  ordinary offers. That is an uncached local fence, not a physical cache
  operation. The stock DCR still requires its separate genuine I-side token.
  The source must quiesce pre-ingress work; the adapter does not classify
  unseen requests as older. General architectural fences, I/O, AMOs and
  local/global memory routing are not supported here.
- `ingress_empty` describes visible native offers, not physical completion.
  `write_commit_pulse` accompanies the exact matched successful final guard
  WRITE, not queue intake, a masked store's lower RMW read, or a failed result.
  `owner_drained` requires no offer, outstanding guard operation or held read
  return, and no recorded failure. The tile still owns matching firmware
  ACK, generation identity and the other transport obligations.
- The stock D bus cannot convey an error. The first diagnosed failure holds
  a separate typed fault record until accepted; affected reads do not receive
  fabricated data and a later fence cannot stand in for a failed store.
  Expect previously offered lower traffic to complete and previously offered
  clean upper responses to remain held. No fault grants an owner-drain
  certificate or implies rollback of media already written. Reset the core,
  adapter, bound guard and old transport together to recover. Finite
  guard tokens are not a defense against indistinguishable equal-tag replay.

Run from an out-of-tree configured build:

```sh
make wave16-dxa-rv64-guarded-ordinary-dmem W16_VERILATOR=/path/to/verilator
```

The [exact receipt](../../../../docs/project/evidence/b2-wave-16/w16-dxa-rv64-guarded-ordinary-dmem.json) records 5,146
checks in 487 cycles. It covers two stock-shaped 16-byte
native ports, exact local DCR token, actual guard RMW/controller/SECDED and
a modeled PHY. Equal upper tag values were tested on different ports.
No CPU, stock I path, cache hierarchy or physical memory was qualified.
