# Computed I32 tile back into the same tensor memory

The optional composition uses the existing guarded gzip record producer,
checked import owner, paid TMEM load consumer, and stock signed INT8 4×4×8
broadcast array with one real modeled Wave 14 TMEM instance. The original
input is written to row 3; a separate writeback owner stores the resulting
16 signed I32 cells in row 4. Both use the same exclusive region and warp.
No second memory or copied input provides the compute or readback data.

## Ownership

- The first owner holds the original real store and receives only its
  stock ACK and bank commits. Only a paid qualified import result can
  admit compute and grant responsibility for the next store. The shared
  router records accepted stock requests, then assigns bank/response
  events to the saved owner, not whichever request happens to be visible.
- A new compute tag simultaneously books the actual tile consumer and the
  result writer. The tile is private and is transferred only on the true
  checked result handshake. Each I32 pair is packed as low even column,
  high odd column. One stock store request carries eight full 64-bit words
  in row-major order; the eight bank commits target word 32. The array implementation and mode are unchanged.
- A stock store ACK alone is not publication. The result writer must
  observe all eight unique exact bank/address/data commits and a matching
  paid OK stock ACK before it can offer a successful result. A held outward
  success is immutable. The separate read-only output descriptor may already
  be offered and held, but is accepted only after the qualified result pays. That load traverses
  the original TMEM engine rather than a bypass copy of the array output.
- The optional path allows one import, one compute/writeback and one
  independent result read per coordinated reset. A fault fences new
  offers. Already offered requests stay held, and eligible older receipts
  can still pay; a refused head need not drain. An unowned response observed before booking
  cannot be requalified by remaining held across a subsequent request.
  Ambiguous or missing proof may require coordinated reset; no rollback
  or timeout-based completion is provided.

The captured result and retained operand are independent rows in one
allocation. Row 5 and the adjacent unused bank in row 4 remain canaries in
the mounted test. An independent comparison withholds only the new owner's
bank-7 observation, not the real bank write or the ACK; it can show that
publication stays blocked over the bounded observed interval, not that a
physical write was lost or later recovered.

This is an optional modeled pre-silicon path. No new external host ABI,
global memory writeback, silicon/FPGA qualification, timing or performance
claim is implied. The default build path is unchanged.
