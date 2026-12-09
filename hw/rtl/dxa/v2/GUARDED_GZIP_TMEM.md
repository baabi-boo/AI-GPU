# Verified 64-byte gzip import into modeled tensor memory

The opt-in profile connects the existing guarded gzip record producer to an
exclusive Wave 14 tensor-memory (TMEM) allocation. It is not the default
execution path, a runtime ABI, a tensor rank-five address generator, or a
WGMMA interface. The production top speaks the real guarded-reader interface;
the verification board mounts the existing guarded HBM controller and a
modeled PHY on the other end.

## Ownership and publication

1. After coordinated reset, the top requests region 1 from the stock TMEM
   allocator for warp 2, rows 0 through 31, columns 0 through 63. It accepts
   only the matching successful allocation receipt. The profile ties off
   other writers, region changes, ECC injection, and scrubbing.
2. One command is allowed per reset. The actual codec command acceptance
   simultaneously books the owner's tag and compressed input length. The
   owner only stages a store from the corresponding successful checked
   64-byte record. A matching typed failure can retire, but never starts a
   store. A wrong byte count or incomplete source cannot produce a store,
   and an error is not a usable all-zero record.
3. The held store targets row 3, starting at logical column 0. Its eight
   64-bit lanes map to banks 0–7, word address 24, in the unswizzled geometry.
   The corresponding high halves lie at logical columns 32–39 and are covered
   by the same allocation. Bytes in each word follow the existing codec's
   low-byte-first packed staging order.
4. The accepted store creates one debt. A matching stock OK acknowledgment
   pays its scheduler-side part; it is not a write completion. The observer
   sees the accepted, noninjected full-word write on the same edge that drives
   each bank's mirror write inputs. Only eight distinct exact bank/address/data
   matches, along with the matching accepted acknowledgment, permit success
   to be offered. The two may arrive in either order. Missing proof is not
   converted to success or treated as written by a timeout. No rollback is
   implied by failures with possible writes.
5. Public acceptance of the held good result opens the read-only descriptor
   interface. It issues real stock 1×8 full-word loads and forwards
   coordinates to the stock allocation bounds checker. Only row 3, columns 0–7 received imported payload;
   the surrounding region remains the stock modeled memory. A later local
   allocation, guard, codec, or import protocol fault denies fresh descriptor offers, but it cannot retract an already held
   descriptor or accepted response. The caller holds descriptor fields and
   VALID until accepted. Recovery from a parked job requires coordinated
   reset of the trusted guard, codec, owner, TMEM and modeled PHY.

The commit observer is default-off in the stock array and subsystem. It does
not steer the SRAM, change stock readiness, or grant publication on inferred
arbitration. It does not report partial read-modify-write, ECC scrub, or
injected writes. Component or simulation evidence does not establish physical
retention, throughput, timing, foundry qualification, or silicon behavior.
