# Optional partitioned patrol on coherent P2

The selector grants a window only when the complete aligned half-open request
fits exactly one enabled compile-time range and obeys that row's beat cap.
Invalid configuration refuses admission. An accepted row stays selected with
the original epoch until the original lease permits retirement. Policy does
not change the default route or take ownership of coherent reads or writes.

The opted-in model permits `[0x2440, 0x2480)` for one beat and
`[0x2480, 0x2500)` for up to two beats. Its positive fixture used the
two ranges in order, held original reports, and accounted for five actual
native reads and the same five modeled PHY reads. A separate run held the
unchanged spanning offer `[0x2440, 0x24c0)` while an unrelated coherent
read completed. The offer did not arm a lease or issue a patrol RUN.

| Configured fixture | Checks | Modeled cycles | Patrol runs | Native reads | Coherent replies |
|---|---:|---:|---:|---:|---:|
| Two allowed windows | 6,525 | 691 | 2 | 5 | 3 |
| Crossing offer held and refused | 3,459 | 266 | 0 | 1 | 1 |

The isolated selector passed 118 checks in 23 vectors and generic Yosys
elaboration/check. The mounted evidence is clean functional modeling only.
It does not demonstrate writes, repair, fault recovery, physical HBM,
timing, or a platform-level security property.

From an out-of-tree RV64 `aigpu-b2-tile` configuration, run
`make wave16-p2-guarded-rs-partitioned` with pinned Verilator 5.050.
That target regenerates optional wiring without counting generated copies as
production, checks 138 actual frontend input roles, and independently compiles
the two-case native model. It uses the same executable with separate initial
state for each case. See the [exact evidence](../../../../docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-partitioned.json)
for proof and tool receipts. Configured source: [`d0ad0b4`](https://github.com/baabi-boo/AI-GPU/commit/d0ad0b43b115d7bb1c875e7f993a32c9d7fc543e).
