# SPDX-License-Identifier: Apache-2.0
import copy
from contextlib import redirect_stderr
from dataclasses import replace
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cold_fixture import fixture
from tools.aigpu_prof import Capture, ProfileError
from tools.aigpu_prof.__main__ import main
from tools.aigpu_prof.compare import compare
from tools.aigpu_prof.dxa import capture
from tools.aigpu_prof.dxa_job import Instrumentation, Job
from tools.aigpu_prof.dxa import launch_timeline as timeline
from tools.aigpu_prof.records import digest, json_bytes, read_json


class Files(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = self.root / "report.json"
        self.output = self.root / "C.i32le"
        self.traces = self.root / "traces"

    def load(self, **kwargs):
        fixture(self.root, **kwargs)
        return Job.load(self.report)

    def test_dense_reduction(self):
        job = self.load()
        full = capture(job, traces=self.traces, output=self.output)
        index = full.index()
        self.assertTrue(full.attributes["replayed"])
        self.assertTrue(full.attributes["output_checked"])
        self.assertEqual([track.duration for track in full.timelines], [3000, 3000])
        values = {k: v.value for k, v in index.items()}
        self.assertEqual(values["committed_ops"], 510)
        self.assertEqual(values["edge_padding_ops"], 1538)
        self.assertEqual(values["host_reduction"], 15)
        self.assertEqual(values["expanded_input"], (3 * 2 + 5) * 17)
        self.assertEqual(values["checked_members"], 4)
        self.assertEqual(values["checked_frame_cells"], 64)
        self.assertEqual(values["checked_output"], 15)
        self.assertEqual(values["outside_children"], 26000)
        self.assertEqual(values["frame_headers"] + values["partial_bytes"] + values["payload_padding"], 400)
        self.assertEqual(values["phy_reads"] + values["phy_writes"], values["physical_traffic"] // 72)
        self.assertEqual(values["checked_a"] + values["checked_b"], values["dense_input"])
        self.assertEqual(values["phase.unresolved"], values["cycles"])

    def test_unpaired_tile_and_encoding_variants(self):
        results = []
        for encoding in ("stored", "fixed", "tail"):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                fixture(root, m=3, k=8, n=2, encoding=encoding)
                job = Job.load(root / "report.json")
                profile = capture(job, traces=root / "traces", output=root / "C.i32le")
                self.assertEqual(profile.index()["dummy_ops"].value, 512)
                self.assertEqual(profile.index()["accepted_ops"].value, 96)
                self.assertEqual(profile.index()["edge_padding_ops"].value, 416)
                results.append(profile)
        self.assertEqual(len({p.attributes["output_sha256"] for p in results}), 1)
        changes = compare([(results[0], results[-1])])
        self.assertLess(next(c for c in changes.changes if c.key == "submitted").delta, 0)

    def test_quarantined_first_pair(self):
        job = self.load(fail=1, m=8)
        profile = capture(job, traces=self.traces)
        index = profile.index()
        self.assertEqual(profile.outcome, "device_failure")
        self.assertEqual(index["accepted_ops"].value, 0)
        self.assertEqual(index["diagnostic_cells"].value, 16)
        self.assertEqual(index["checked_output"].value, 0)
        self.assertEqual(index["unlaunched"].value, 3)
        self.assertEqual(index["discarded_cycles"].value, 3000)
        self.assertNotIn("packing_efficiency", index)
        self.assertNotIn("output_rate", index)
        self.assertNotIn("pair_rate", index)
        with self.assertRaises(ProfileError):
            compare([(profile, profile)])
        with self.assertRaises(ProfileError):
            capture(job, output=self.output)

    def test_later_error_keeps_earlier_cost(self):
        job = self.load(fail=2, encoding="tail")
        values = capture(job, traces=self.traces).index()
        self.assertEqual(values["accepted_ops"].value, 408)
        self.assertEqual(values["committed_ops"].value, 0)
        self.assertEqual(values["cycles"].value, 6000)
        self.assertEqual(values["checked_frame_cells"].value, 32)
        self.assertEqual(values["diagnostic_cells"].value, 16)
        self.assertEqual(values["dense_output"].value, 0)

    def test_report_cannot_choose_observed_files(self):
        data = fixture(self.root)
        data.update(trace_dir="/missing/trace", cwd="/unrelated")
        self.report.write_bytes(json_bytes(data))
        job = Job.load(self.report)
        only = capture(job)
        with_file = capture(job, output=self.output)
        self.assertFalse(only.attributes["replayed"])
        self.assertFalse(with_file.attributes["replayed"])
        self.assertTrue(with_file.attributes["output_checked"])
        self.assertTrue(capture(job, traces=self.traces).attributes["replayed"])
        self.output.write_bytes(bytes(60))
        with self.assertRaisesRegex(ProfileError, "published result"):
            capture(job, output=self.output)

    def test_transport_mutations(self):
        job = self.load()
        pair = self.traces / "pair-0002"
        for name in ("second.gz", "first.gz", "stderr.log", "stdout.bin"):
            path = pair / name
            original = path.read_bytes()
            with self.subTest(name=name):
                path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                with self.assertRaisesRegex(ProfileError, r"pair-0002.*changed capture"):
                    capture(job, traces=self.traces)
                path.write_bytes(original)
        pair.rename(self.root / "moved")
        pair.symlink_to(self.root / "moved", target_is_directory=True)
        with self.assertRaisesRegex(ProfileError, "pair-0002"):
            capture(job, traces=self.traces)

    def test_changed_result_rehashed(self):
        data = fixture(self.root)
        run = data["runs"][0]
        path = self.traces / "pair-0001" / "stdout.bin"
        frame = bytearray(path.read_bytes())
        frame[44] ^= 1
        path.write_bytes(frame)
        run["stdout_sha256"] = digest(frame)
        run["slots"][0]["payload_sha256"] = digest(frame[44:108])
        self.report.write_bytes(json_bytes(data))
        with self.assertRaisesRegex(ProfileError, "cell"):
            capture(Job.load(self.report), traces=self.traces)

    def test_declared_tail_and_actual_blocks(self):
        data = fixture(self.root, encoding="tail", m=4, k=7, n=4)
        slot = data["runs"][0]["slots"][0]
        self.assertEqual(slot["deflate_blocks"], ["stored", "fixed"])
        slot["deflate_blocks"] = ["stored"]
        self.report.write_bytes(json_bytes(data))
        with self.assertRaisesRegex(ProfileError, "tail layout"):
            capture(Job.load(self.report), traces=self.traces)

    def test_inconsistent_records(self):
        good = fixture(self.root)
        for path, value in (
            (("observed", "useful_ops"), 300),
            (("observed", "corrections"), False),
            (("runs", 0, "events", "SIM", "phy_paid"), 0),
            (("runs", 1, "run_id"), good["runs"][0]["run_id"]),
            (("runs", 1, "slots", 0, "padding"), True),
            (("runs", 0, "slots", 0, "origin", "row"), 4),
            (("runs", 0, "slots", 0, "gzip_bytes"), 150),
            (("runs", 0, "events", "SECOND_HOST", "paid"), 0),
            (("runs", 0, "events", "SIM", "cycles"), -1),
            (("runs", 0, "events", "SIM", "commands"), 24),
            (("model", "options"), ["--second-read-failure"]),
            (("model", "options"), ["--second-source-windows"]),
            (("model", "xlen"), 32),
            (("output_bytes",), 0),
            (("shape", "m"), 3.0),
            (("elapsed_host_ns",), 1),
        ):
            with self.subTest(path=path):
                record = copy.deepcopy(good)
                node = record
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
                self.report.write_bytes(json_bytes(record))
                with self.assertRaises(ProfileError):
                    Job.load(self.report)

    def test_cli_replay_and_export(self):
        fixture(self.root)
        profile = self.root / "profile.json"
        args = ["dxa", str(self.report), "--format", "json", "-o", str(profile),
                "--trace-dir", str(self.traces), "--check-output", str(self.output)]
        self.assertEqual(main(args), 0)
        parsed = Capture.from_record(read_json(profile))
        self.assertEqual(len(parsed.timelines), 2)
        for fmt in ("html", "metrics", "intervals", "text", "trace"):
            target = self.root / fmt
            action = ["show", str(profile), "--format", fmt, "-o", str(target)]
            if fmt == "trace":
                action.extend(["--clock-hz", "110000"])
            self.assertEqual(main(action), 0)
            self.assertGreater(target.stat().st_size, 100)
        with redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(args), 2)
        self.assertIn("already exists", errors.getvalue())


def _cfg(install, base):
    tags = [161, 193] if install else [156, 252]
    fields = "1:1:0:576:768" if install else "0:0:0:0:0"
    rows = [f"{base+1}:{i}:0:{tag}:0:{fields}:0" for i, tag in enumerate(tags)]
    for delay, lane in zip((4, 7), (0, 1) if install else (1, 0)):
        rows.append(f"{base+delay}:{lane}:1:{tags[lane]}:{int(not install)}:0:0:0:0:0:{1 if install else 4}")
    return rows


def _stock(failed):
    def trace(start, opcode):
        return ",".join(f"{start+i}:{int(i%2 == 0)}:{op}:0:0:0:0" for i, op in enumerate((opcode, 0, 2, 0)))
    stock = dict(first_host_cycle=100, setup_cmd_cycle=120, setup_paid_cycle=158, setup=trace(126, 0))
    if not failed:
        stock.update(second_host_cycle=2740, retire_cmd_cycle=2750, lower_cmd_cycle=2760, lower_paid_cycle=2780,
                     public_paid_cycle=2795, reuse_cycle=2800, retire=trace(2761, 1))
    return stock


def _windows(launch):
    events = copy.deepcopy(launch.events)
    events["SECOND_TMEM_STOCK"] = _stock(launch.failed)
    events["SECOND_SOURCE"] = dict(install_cmd=169, install_paid=188, consume=190, handoff=1900,
                                   close_cmd=2810, close_paid=2829, ack=2831, raw_revoked=3, quiet_tail_samples=4)
    end = 2835
    revoke = 2810
    if launch.failed:
        events["SECOND_READ_FAILURE"] = dict(verify_cycle=2016, offer_cycle=2017, paid_cycle=2028, quiet_tail_samples=64)
        revoke = 2093
        events["SECOND_SOURCE_ERROR_REVOKE"] = dict(cmd_cycle=revoke, offer_cycle=2101, paid_cycle=2112,
                                                     quiet_tail_samples=64)
        end = 2176
    events["SIM"]["cycles"] = end
    rows = _cfg(True, 169) + _cfg(False, revoke)
    events["SECOND_SOURCE_CFG"] = dict(count=len(rows), trace=",".join(rows))
    events["SECOND_SOURCE_FEED"] = dict(last_cycle=1800, terminal_cycle=1804)
    edges = []
    for i in range(launch.slots[1].reads):
        lane = i % 2
        tag = 130 + i - 2 * lane
        begin = 193 + 44 * (i // 2) + lane
        beat = (576 + 8 * i) // 64
        edges.append((begin, lane, 0, tag, beat))
        edges.append((begin + 18 + 16 * lane, lane, 1, tag, 0))
    trace = ",".join(":".join(map(str, edge)) for edge in sorted(edges))
    events["SECOND_SOURCE_GUARD"] = dict(count=len(edges), trace=trace)
    return replace(launch, events=events)


class Windows(unittest.TestCase):
    def test_cycle_boundaries(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root, encoding="fixed", k=2, n=2)
            launch = _windows(Job.load(root / "report.json").launches[0])
            track = timeline(launch)
            lanes = track.lanes()
            self.assertEqual(sum(i.duration for i in lanes["Pair phases"]), 2835)
            self.assertEqual(len(lanes["Load bounds"]), 2)
            self.assertEqual(len(lanes["Reconstructed loads"]), launch.slots[1].reads - 2)
            self.assertEqual(len(lanes["TMEM allocator"]), 4)
            self.assertEqual(len(lanes["Permission 1"]), 2)
            launch.events["SECOND_SOURCE"]["ack"] += 1
            with self.assertRaises(ProfileError):
                timeline(launch)

    def test_failure_path(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root, encoding="tail", m=1, k=1, n=1, fail=1)
            job = Job.load(root / "report.json")
            launch = _windows(job.launches[0])
            flags = Instrumentation.parse(["--second-source-windows", "--second-read-failure",
                                           "--second-source-error-revoke"])
            profile = capture(replace(job, launches=(launch,), flags=flags))
            values = profile.index()
            self.assertEqual(values["phase.quiet"].value, 128)
            self.assertGreater(values["guard_overlap"].value, 0)
            self.assertNotIn("phase.retire", values)
            launch.events["SECOND_SOURCE_GUARD"]["trace"] = "1:0:0:129:9"
            with self.assertRaises(ProfileError):
                timeline(launch)


if __name__ == "__main__":
    unittest.main()
