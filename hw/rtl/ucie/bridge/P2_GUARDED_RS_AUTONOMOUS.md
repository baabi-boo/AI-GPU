# Optional coherent P2 with autonomous patrol

P152 connects the existing timed maintenance controller to the modeled
memory interface of the original single-die coherent P2 profile. The
coherent SoC and its typed backing response owner are unchanged. The default
build and the old standalone patrol and coherent profiles are unaffected.

## Ownership and scope

The scheduler uses the existing maintenance span request and result ports,
not the coherent client's request or reply channel. It only attaches to a
fixed three-beat interval, `[0x2440, 0x2500)`, across lanes 1–3. The stock
per-lane logic still accounts for foreground pressure. The exported round is the
actual stock span report accompanied by the owning scheduler epoch and index.
Pausing its consumer does not acknowledge the held report or drain a coherent
request. The modeled watchdog and scheduler limits are unchanged.

The clean directed workload verifies two autonomous rounds. A distinct
coherent peer completes while the first round's lane-2 memory read is
unpaid. After the first round’s memory reads finish, a coherent request to the
same address fetches the original data. A second request hits warm without
a new backing read. Both complete while the first original patrol report
is held. The second round waits for that report to be paid and the next
cadence interval to elapse.

| Configured native checks | Model cycles | Rounds | Native reads | PHY reads | Coherent replies |
|---:|---:|---:|---:|---:|---:|
| 4,492 | 633 | 2 | 8 | 8 | 3 |

The report stayed held for 147 modeled cycles; the second accepted round
was 71 cycles after the first report payment with a configured 70-cycle
interval. Results do not measure hardware timing, verify a failure or
repair-concurrency case, or qualify physical HBM.

## Reproduce

From a separate RV64 build directory configured with `--xlen=64
--profile=aigpu-b2-tile --osversion=ubuntu/focal`, use the repository's
pinned Verilator and run `make wave16-p2-guarded-rs-autonomous`. This fresh build
reversibly derives the projected stock files and uses the original
single-die split native-build requirements. Its 136 Verilator inputs include
tool support files as well as HDL. It leaves a summary, intermediate logs,
and exact input digests in the run output.

- Configured source: [`920afe6`](https://github.com/baabi-boo/AI-GPU/commit/920afe6a388c3ae3ef45ba170d234ef5a9064de6)
- [Measured evidence](../../../../docs/project/evidence/b2-wave-16/w16-p2-guarded-rs-autonomous.json)
