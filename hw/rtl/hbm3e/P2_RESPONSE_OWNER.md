# Optional P2 backing-response owner

The frozen P2 cache port consumes read-fill completions but posts writes.
The modeled P97 endpoint returns one record per completed read or write, and
that record does not carry the operation. A direct connection would not
supply enough information to distinguish those two uses. This standalone
optional owner saves the operation from each accepted request so the two
kinds of completion have separate outputs.

Each slice has a separate registered slot and at most one accepted backing
request awaiting payment. It captures on the actual source valid/ready edge,
not on an offered but unaccepted request. The saved complete request remains
stable until its backing handshake. Only a response from the same slice
matching the entire saved transaction ID and address can pay that slot. The
response must also have matching error/poison information, with zero data
for a write or a failed read. Only a read can reach the P2 fill port; the
separate write receipt distinguishes committed, successful no-op, modeled
backing error, and local rejection. A source's posted write acceptance is
not the backing write's completion or a persistence guarantee.

The narrow tested profile has two slices, fixed non-overlapping 64-byte
aligned windows each contained in one 4 KiB page, trusted partitions 1 and 6,
and only lower sectors of the frozen single-die home hash. The high window's
end is 4 GiB exclusive. A locally rejected read has a typed zeroed error
without issuing backing work; a locally rejected write reports on its
separate port. A malformed or premature backing head cannot pay saved
debt. Once refused, that slice will not silently accept the same held head
later; the independent healthy slice remains eligible. Reset coordination
with both endpoints is required. An indistinguishable equal-ID/address old
replay after reuse cannot be identified from the available response fields.

The isolated tests drive these ports directly. They do not attach the
frozen NoC, cache or P97 endpoint. The generic leaf mapping establishes
mapped structural cones, not equivalence, timing or physical hardware.
Defaults and routed coherent P2 are unchanged.

## Measured verification

The [two-slice P2 response owner](../../../docs/project/evidence/b2-wave-16/w16-hbm3e-p2-response-owner.json) passed **3,702** asserted
checks in four standalone modes. A true accepted request records which slice
owns it and whether it is a read or write. Matching read results feed only the
fill output; modeled write results use a separate held receipt. The tests
covered equal numeric IDs across independent slices, later reuse at different
addresses, held results, typed no-op and error outcomes, and early or malformed
replies that cannot spend the original debt while the healthy peer continues.

A fresh generic Yosys map found 25 ports and 9,008 generic cells including
2,316 flip-flops. Its mapped register cones were disjoint across slices:
1,158 flip-flops each with no opposite-slice input dependence. These results
qualify the optional isolated owner only, not a connection to the actual
coherent SoC or physical memory, a mapped equivalence proof, or hardware
performance.

```sh
make wave16-hbm3e-p2-response-owner W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys W16_SLANG_PLUGIN=/path/to/slang.so
```
