# SPDX-License-Identifier: Apache-2.0
"""Exercise the documented precision and aggregation of the native performance reporter."""

from contextlib import redirect_stderr
from dataclasses import replace
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.aigpu_prof import Capture, ProfileError
from tools.aigpu_prof.__main__ import main
from tools.aigpu_prof.compare import compare
from tools.aigpu_prof.pmu import Source, capture
from tools.aigpu_prof.pmu_decode import Configuration, load_sample, samples
from tools.aigpu_prof.pmu_validate import validate
from tools.aigpu_prof.records import read_json
from tools.aigpu_prof.roofline import Work

STAMP = (b"-O2 -DVX_CFG_NUM_CLUSTERS=1 -D VX_CFG_NUM_CORES=2 -DVX_CFG_NUM_WARPS=4 "
         b"-DVX_CFG_NUM_THREADS=8 -DVX_CFG_SOCKET_SIZE=2 -DVX_CFG_ISSUE_WIDTH=2 "
         b"-DVX_PROFILE=unit-test -DVX_CFG_XLEN=64 -DPERF_ENABLE -DSOMETHING=else")
SUMMARY = "instrs=150, cycles=100, IPC=1.500"
DRAM = "memory: reqs=10 (r=7, w=3), lat=11.2 cyc, bank_st=10 (utility=50%)"
MEMORY = [
    "core0: lmem: reqs=12, bank_stalls=4 (utility=75%)",
    "core0: coalescer: misses=3",
    "core0: vm: tlb_reads=16, hit=50%, evicts=5, ptw_walks=8, ptw_avg_lat=3.00",
    "core1: lmem: reqs=3, bank_stalls=1 (utility=75%)",
    "core1: coalescer: misses=0",
    "core1: vm: tlb_reads=4, hit=50%, evicts=0, ptw_walks=2, ptw_avg_lat=8.00",
    DRAM,
]
CACHE = "reqs=10, miss_r=3 (hit=50%), miss_w=1 (hit=75%), evicts=1"
DENSE = [
    "core0: tcu: tbuf_stalls=1, tbuf_cache_hits=6, lmem_reads=11",
    "core1: tcu: tbuf_stalls=3, tbuf_cache_hits=4, lmem_reads=22",
    "tcu: total_tbuf_stalls=4, total_tbuf_cache_hits=10, total_lmem_reads=33",
]


def _core():
    log = []
    for unit, loads, duty, count, elapsed in (("core0: ", 10, 2, 100, 100), ("core1: ", 6, 1, 50, 50),
                                              ("", 16, 3, 150, 100)):
        rows = [
            "scheduler: idle=104%, occupancy=3.0 (75%), simt_util=3.0 (38%)",
            "stalls: fetch=4%, ibuf=0%, scrb=20%, opds=0%, alu=5%, lsu=1%, sfu=3%, tcu=0%",
            "inst_mix: alu=34%, lsu=45%, sfu=16%, tcu=5%",
            f"branches: total={duty*10}, divergent={duty} (rate=10%)",
            f"memory: ifetch_lat=1.00, load_lat=3.04, loads={loads}, stores={duty}",
            f"instrs={count}, cycles={elapsed}, IPC={count/elapsed:.3f}",
        ]
        log.extend(unit + row for row in rows)
    return log


def text(rows):
    return b"startup\n" + "".join("PERF: " + r + "\n" for r in rows).encode("ascii") + b"PASSED!\n"


class CounterChecks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stamp = self.root / "simx_config.stamp"
        self.stamp.write_bytes(STAMP)
        self.counter = 0

    def source(self, mode, rows):
        self.counter += 1
        path = self.root / f"sample-{self.counter}.log"
        path.write_bytes(text(rows))
        return Source(mode, path, self.stamp)

    def profile(self, *parts, work=Work(), detail=True):
        return capture(parts, workload="tiles=4", driver="simx", work=work, detail=detail)

    def test_shape(self):
        cfg = Configuration.parse(STAMP)
        self.assertEqual(cfg.cores, 2)
        self.assertEqual(cfg.sockets, (0,))
        self.assertEqual(cfg.cluster_heads, (0,))
        self.assertTrue(cfg.perf_enabled)
        for ending in (b" -UVX_CFG_NUM_CORES", b" -DVX_CFG_NUM_THREADS=4", b" -UPERF_ENABLE",
                       b" -D VX_CFG_ISSUE_WIDTH=two", b" 'unterminated"):
            with self.subTest(ending=ending), self.assertRaises(ProfileError):
                Configuration.parse(STAMP + ending)
        with self.assertRaises(ProfileError):
            Configuration.parse(b"-DNDEBUG")
        self.stamp.write_bytes(STAMP.replace(b" -DPERF_ENABLE", b""))
        self.assertEqual(self.profile(self.source(0, [SUMMARY])).index()["instructions"].value, 150)
        with self.assertRaisesRegex(ProfileError, "PERF_ENABLE"):
            self.profile(self.source(11, [*DENSE, SUMMARY]))

    def test_disjoint_replays(self):
        base = self.source(0, [SUMMARY])
        memory = self.source(7, [*MEMORY, SUMMARY])
        core = self.source(1, _core())
        tensor = self.source(11, [*DENSE, SUMMARY])
        profile = self.profile(tensor, core, memory, base)
        values = {key: m.value for key, m in profile.index().items()}
        self.assertEqual(profile.attributes["counter_class"], "base,core,mem,tcu")
        self.assertEqual(values["instructions"], 150)
        self.assertEqual(values["ipc"], 1.5)
        self.assertEqual(values["cycle_balance"], 75)
        self.assertEqual(values["weighted_ipc"], 1)
        self.assertEqual(values["retirement_fairness"], 0.9)
        self.assertEqual(values["scheduler.idle"], 104)
        self.assertEqual(values["core1.instructions"], 50)
        self.assertEqual(values["divergence"], 10)
        self.assertEqual(values["vm.walk_latency"], 4)
        self.assertEqual(values["tcu.local_reads"], 33)
        self.assertEqual(values["lmem.utility"], 75)
        self.assertEqual(values["dram.read_share"], 70)
        aggregate = self.profile(base, memory, core, tensor, detail=False)
        self.assertEqual(aggregate.source_sha256, profile.source_sha256)
        self.assertNotIn("core1.instructions", aggregate.index())
        self.assertNotIn("tcu.rep0.stalls", aggregate.index())
        self.assertEqual(aggregate.index()["retirement_fairness"].value, 0.9)
        with self.assertRaises(ProfileError):
            compare([(profile, aggregate)])

    def test_idle_contributions_from_zero_cycle_core(self):
        active = [s.replace("idle=104%", "idle=20%") for s in _core() if s.startswith("core0: ")]
        disabled = [
            "core1: scheduler: idle=0%, occupancy=0.0 (0%), simt_util=0.0 (0%)",
            "core1: stalls: fetch=0%, ibuf=0%, scrb=0%, opds=0%, alu=0%, lsu=0%, sfu=0%, tcu=0%",
            "core1: inst_mix: alu=0%, lsu=0%, sfu=0%, tcu=0%",
            "core1: branches: total=0, divergent=0 (rate=0%)",
            "core1: memory: ifetch_lat=0.00, load_lat=0.00, loads=0, stores=0",
            "core1: instrs=0, cycles=0, IPC=0.000",
        ]
        total = [s.removeprefix("core0: ").replace("idle=20%", "idle=120%") for s in active]
        dump = active + disabled + total
        profile = self.profile(self.source(1, dump))
        self.assertEqual(profile.index()["scheduler.idle"].value, 120)
        self.assertEqual(profile.index()["cores_with_work"].value, 1)
        self.assertNotIn("core1.ipc", profile.index())
        with self.assertRaisesRegex(ProfileError, "lower bound"):
            self.profile(self.source(1, [s.replace("idle=120%", "idle=15%") for s in dump]))
        with self.assertRaisesRegex(ProfileError, "zero-cycle"):
            self.profile(self.source(1, [s.replace("idle=0%", "idle=1%") for s in dump]))

    def test_blank_counter(self):
        empty = self.profile(self.source(0, ["instrs=0, cycles=0, IPC=0.000"]))
        self.assertEqual(empty.outcome, "empty")
        self.assertNotIn("ipc", empty.index())
        with self.assertRaises(ProfileError):
            compare([(empty, empty)])

    def test_cache_levels(self):
        sources = [
            self.source(3, ["core0: icache: reads=12, miss=3 (hit=75%), mshr_st=3 (utility=50%)", SUMMARY]),
            self.source(4, [f"core0: dcache: {CACHE}, bank_st=0 (utility=100%)", SUMMARY]),
            self.source(5, [f"core0: l2cache: {CACHE}", SUMMARY]),
            self.source(6, [f"l3cache: {CACHE}", SUMMARY]),
        ]
        profile = self.profile(*sources)
        self.assertEqual(profile.index()["icache.hit_rate"].value, 75)
        self.assertEqual(profile.index()["icache.mshr_utility"].value, 50)
        for level in ("dcache", "l2cache", "l3cache"):
            self.assertEqual(profile.index()[level + ".hit_rate"].value, 60)
        disabled = self.profile(self.source(6, ["l3cache: disabled", SUMMARY]))
        self.assertTrue(disabled.attributes["l3cache_disabled"])
        self.assertNotIn("l3cache.hit_rate", disabled.index())
        with self.assertRaises(ProfileError):
            self.profile(self.source(5, [f"core1: l2cache: {CACHE}", SUMMARY]))

    def test_cluster_deduplication(self):
        self.stamp.write_bytes(STAMP.replace(b"CLUSTERS=1", b"CLUSTERS=2"))
        rows = [
            "core0: dxa: transfers=1, gmem_reads=2, gmem_dedup=1 (rate=33%), lmem_writes=2, avg_gmem_lat=4.0, noslot_stalls=0",
            "core2: dxa: transfers=3, gmem_reads=6, gmem_dedup=1 (rate=14%), lmem_writes=7, avg_gmem_lat=8.0, noslot_stalls=1",
            "dxa: transfers=4, gmem_reads=8, gmem_dedup=2 (rate=20%), lmem_writes=9, avg_gmem_lat=7.0, noslot_stalls=1",
            SUMMARY,
        ]
        profile = self.profile(self.source(16, rows))
        self.assertEqual(profile.index()["dxa.transfers"].value, 4)
        self.assertEqual(profile.index()["dxa.dedup_rate"].value, 20)
        self.assertEqual(profile.index()["dxa.latency"].value, 7)
        with self.assertRaisesRegex(ProfileError, "weighted"):
            self.profile(self.source(16, [s.replace("lat=7.0", "lat=6.0") for s in rows]))

    def test_integrity(self):
        cases = [
            (1, [row for row in _core() if not row.startswith("core1:")]),
            (1, [s.replace("104%", "104x") for s in _core()]),
            (1, [s.replace("1.500", "0.500") for s in _core()]),
            (1, [s.replace("loads=16", "loads=12") for s in _core()]),
            (1, [s.replace("simt_util=3.0", "simt_util=7.0") for s in _core()]),
            (7, [*MEMORY, DRAM, SUMMARY]),
            (7, [*MEMORY[:-1], DRAM.replace("reqs=10", "reqs=11"), SUMMARY]),
            (7, [*MEMORY[:-1], DRAM.replace("50%", "56%"), SUMMARY]),
            (7, [*MEMORY[1:], SUMMARY]),
            (0, [*DENSE, SUMMARY]),
            (0, [SUMMARY.replace("1.500", "1.5")]),
            (0, [SUMMARY.replace("150,", str(2**64) + ",")]),
            (11, [DENSE[1], DENSE[2], SUMMARY]),
            (11, [DENSE[0], DENSE[1], DENSE[2].replace("reads=33", "reads=30"), SUMMARY]),
            (2, [SUMMARY]),
        ]
        for i, (mode, rows) in enumerate(cases):
            with self.subTest(index=i), self.assertRaises(ProfileError):
                self.profile(self.source(mode, rows))

    def test_sample_selection_and_trailing_record(self):
        source = self.source(0, [SUMMARY, SUMMARY])
        with self.assertRaisesRegex(ProfileError, "multiple"):
            self.profile(source)
        selected = self.profile(replace(source, sample=2))
        self.assertEqual(selected.attributes["base_sample"], 2)
        with self.assertRaises(ProfileError):
            load_sample(source.log, 3)
        with self.assertRaises(ProfileError):
            load_sample(source.log, 0)
        with self.assertRaises(ProfileError):
            list(samples(text([SUMMARY, DRAM])))
        with self.assertRaises(ProfileError):
            list(samples(b"context without summary\n"))
        with self.assertRaises(ProfileError):
            list(samples(b"PERF: \xff\n"))

    def test_cannot_merge_disparate_runs(self):
        base = self.source(0, [SUMMARY])
        mem = self.source(7, [*MEMORY, SUMMARY])
        with self.assertRaisesRegex(ProfileError, "duplicate counter"):
            self.profile(mem, mem)
        other = self.root / "stamp2"
        other.write_bytes(STAMP + b" -DVX_CFG_LMEM_ENABLE")
        with self.assertRaisesRegex(ProfileError, "runtime stamp"):
            self.profile(base, replace(mem, stamp=other))
        with self.assertRaisesRegex(ProfileError, "replay totals"):
            self.profile(self.source(0, ["instrs=300, cycles=200, IPC=1.500"]), mem)

    def test_roofline(self):
        memory = self.source(7, [*MEMORY, SUMMARY])
        result = self.profile(memory, work=Work(1280, 64, 32, 8))
        values = {k: m.value for k, m in result.index().items()}
        self.assertEqual(values["intensity"], 2)
        self.assertEqual(values["roofline.crossover"], 4)
        self.assertEqual(values["roofline.ceiling"], 16)
        self.assertEqual(values["roofline.attainment"], 80)
        other = self.profile(memory, work=Work(1280, 64, 32, 16))
        with self.assertRaises(ProfileError):
            compare([(result, other)])
        for args in ((True,), (1, 40), (1, 64, 12), (1, 64, 0, 1), (1, 64, float("nan"), 4)):
            with self.assertRaises(ProfileError):
                Work(*args)
        with self.assertRaisesRegex(ProfileError, "memory counter"):
            self.profile(self.source(0, [SUMMARY]), work=Work(100, 64))

    def test_command(self):
        memory = self.source(7, [*MEMORY, SUMMARY])
        core = self.source(1, _core())
        output = self.root / "file.json"
        args = ["pmu", str(core.log), "--config", str(core.stamp), "--driver", "simx",
                "--workload", "matvec", "--counter-class", "1", "--join", "7", str(memory.log),
                str(memory.stamp), "--ops", "1280", "--block-bytes", "64", "--peak-ops", "32",
                "--peak-bytes", "8", "--format", "json", "--out", str(output)]
        self.assertEqual(main(args), 0)
        profile = Capture.from_record(read_json(output))
        self.assertEqual(profile.index()["roofline.attainment"].value, 80)
        with redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(args + ["--join", "2", "x", "y"]), 2)
        self.assertIn("invalid counter class", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
