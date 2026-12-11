# Replay the stock tensor-memory store origin proof

The opt-in `EXPORT_FULL_WRITE_ORIGIN` observation carries the actual stock
ST engine's active {warp, tag} through the accepted write-arbiter slot.
It advances on the stock slot's load condition and stays with the selected
beats under backpressure. A non-ST grant or unknown ownership cannot
supply a valid ST token. Accepted nonzero-mask lane contributions pass
through the stock serializer and crossbar; the observation only credits
a modeled all-byte SRAM commit with one unambiguous writer. READY, data,
addresses and write enables do not depend on the observation.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-tmem-stock-write-origin W16_VERILATOR=/path/to/verilator \
  W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
```

At [`5edeffb`](https://github.com/baabi-boo/AI-GPU/commit/5edeffb09862f95830720687ad412b59244dc650), the generated stock-native fixture ran 805 checks and
matched 16 bank commits to two actual stock store requests. The stores had
the same warp, addresses, and data but different active tags. The real LD
path read back the shared expected data after both stores; it does not
distinguish the data payloads. The stock fixture has no MMA traffic.
A separate four-state pin test ran eight shadow ownership checks,
including a synthetic MMA-marked grant, backpressure and uncertain inputs.

The observation is disabled in the default configuration. It does not
authorize guarded import, establish hardware clearing, or complete a
second job. See the [source and simulation receipt](evidence/b2-wave-16/w16-tmem-stock-store-origin.json).

For an older digest-pinned proof, use the exact source linked from that
proof's receipt. The six cold profile replays in this receipt do not
replace an earlier proof's source hashes.
