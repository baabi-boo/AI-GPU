# SPDX-License-Identifier: Apache-2.0
from dataclasses import replace
import csv
import io
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from tools.aigpu_prof import Capture, Interval, Measure, ProfileError, Timeline
from tools.aigpu_prof.compare import compare
from tools.aigpu_prof.export import chrome_trace, intervals_csv, measures_csv, text_comparison
from tools.aigpu_prof.profile import Measures, concurrency
from tools.aigpu_prof.records import digest, json_bytes, parse_json, publish, read_bytes, same
from tools.aigpu_prof.report import html_report


def sample(value=10, *, key="a", variant="stored", unit="cycles"):
    span = Interval("unit", "compute", "work", 1, 6, {"size": 12, "ok": True})
    edge = Interval("unit", "signal", "commit", 6, 6)
    track = Timeline("local 0", unit, 10, (span, edge))
    attr = {
        "m": 1, "n": 3, "k": 4, "encoding": variant, "replayed": False,
        "output_checked": False, "a_sha256": "a" * 64, "b_sha256": "b" * 64,
        "output_sha256": "c" * 64, "elf_sha256": "d" * 64, "tool_sha256": "e" * 64,
        "model_revision": "e" * 40,
    }
    measure = Measure("cycles", value, unit, "Model", "Reported duration")
    return Capture("dxa", "sample", digest(key.encode()), "host fixture", "complete",
                   attr, (measure,), (track,))


class Intervals(unittest.TestCase):
    def test_window(self):
        track = sample().timelines[0]
        self.assertEqual(track.window(2, 4).intervals,
                         (Interval("unit", "compute", "work", 0, 2,
                                   {"size": 12, "ok": True, "clipped": True}),))
        self.assertEqual(track.window(0, 6).intervals, track.intervals[:1])
        self.assertEqual(track.window(6, 10).intervals[0].start, 0)
        self.assertEqual(track.window(1, 9).window(2, 3).attributes["offset"], 3)
        last = Timeline("x", "cycles", 6, track.intervals)
        self.assertEqual(len(last.window(1, 6).intervals), 2)
        for bounds in ((2, 2), (-1, 3), (4, 11), (8, 9), (True, 4)):
            with self.subTest(bounds=bounds), self.assertRaises(ProfileError):
                track.window(*bounds)

    def test_overlap_against_tick_count(self):
        rng = random.Random(19038)
        for _ in range(300):
            limit = rng.randint(1, 100)
            ranges = [sorted((rng.randint(0, limit), rng.randint(0, limit)))
                      for _ in range(rng.randrange(24))]
            spans = [Interval("s", "task", "test", a, b) for a, b in ranges]
            actual = concurrency(spans, limit)
            expected = [sum(a <= i < b for a, b in ranges) for i in range(limit)]
            self.assertEqual(actual, {n: expected.count(n) for n in set(expected)})
            self.assertEqual(sum(d * count for d, count in actual.items()),
                             sum(span.duration for span in spans))
        self.assertRaises(ProfileError, concurrency, [Interval("a", "b", "c", 0, 7)], 6)

    def test_quantiles(self):
        metrics = Measures()
        metrics.distribution("lat", [1, 4, 3, 2, 90], "cycles", "Time", "latency")
        metrics.ratio("optional", 3, 0, "×", "Time", "no observation")
        self.assertRaises(ProfileError, metrics.add, "lat.p50", 1, "×", "Time", "collision")
        self.assertEqual({m.key: m.value for m in metrics.finish()},
                         {"lat.min": 1, "lat.max": 90, "lat.mean": 20, "lat.p50": 3, "lat.p95": 90})

    def test_export_clocks(self):
        self.assertRaises(ProfileError, chrome_trace, sample())
        self.assertRaises(ProfileError, chrome_trace, sample(unit="ns"), clock_hz=400_000_000)
        result = chrome_trace(sample(), clock_hz=400_000_000)
        item, edge = result["traceEvents"][-2:]
        self.assertEqual(item["ph"], "X")
        self.assertEqual(item["dur"], .0125)
        self.assertEqual(item["ts"], .0025)
        self.assertEqual(edge["ph"], "i")
        self.assertEqual(edge["args"]["start_tick"], 6)
        self.assertEqual(chrome_trace(sample(unit="ns"))["traceEvents"][-1]["ts"], .006)

    def test_tables(self):
        capture = replace(sample(), name="=1+1")
        rows = list(csv.reader(io.StringIO(measures_csv(capture).decode())))
        self.assertEqual(rows[1][0], "'=1+1")
        self.assertEqual(rows[1][5:7], ["10", "cycles"])
        events = list(csv.DictReader(io.StringIO(intervals_csv(capture).decode())))
        self.assertEqual(json.loads(events[0]["attributes"]), {"ok": True, "size": 12})
        self.assertEqual(events[1]["duration"], "0")

    def test_html_escaping(self):
        label = '</script><img src="does-not-exist">'
        capture = sample()
        track = replace(capture.timelines[0], name=label)
        html = html_report(replace(capture, name=label, timelines=(track,))).decode()
        self.assertNotIn("<img", html)
        self.assertIn("&lt;/script&gt;", html)
        data = html.split('id="timelines" type="application/json">')[1].split("</script>")[0]
        self.assertEqual(json.loads(data)[0]["name"], label)
        self.assertIn("default-src 'none'", html)


class Storage(unittest.TestCase):
    def test_strict_json(self):
        for bad in (b'{"a":1,"a":2}', b'{"a":{"b":1,"b":2}}', b'NaN', b'1e9999', b'\xff'):
            with self.subTest(data=bad), self.assertRaises(ProfileError):
                parse_json(bad, "input")
        self.assertRaises(ProfileError, same, [{"x": True}], [{"x": 1}], "value")

    def test_round_trip(self):
        raw = json_bytes(sample().as_record())
        restored = Capture.from_record(parse_json(raw, "test"))
        self.assertEqual(restored, sample())
        self.assertEqual(raw, json_bytes(restored.as_record()))

    def test_failed_validation(self):
        for path, value in [(("extra",), 1), (("kind",), False),
                            (("measures", 0, "value"), float("nan")),
                            (("timelines", 0, "intervals", 0, "end"), 11),
                            (("timelines", 0, "intervals", 1, "start"), 7),
                            (("timelines", 0, "intervals", 0, "lane"), ""),
                            (("timelines", 0, "unit"), "unknown"),
                            (("attributes", "a"), [1]), (("source_sha256",), "x")]:
            record = json.loads(json_bytes(sample().as_record()))
            where = record
            for name in path[:-1]:
                where = where[name]
            where[path[-1]] = value
            with self.subTest(field=path), self.assertRaises(ProfileError):
                Capture.from_record(record)

    def test_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report"
            publish(path, b"first")
            self.assertRaises(ProfileError, publish, path, b"second")
            self.assertEqual(read_bytes(path, 5), b"first")
            self.assertRaises(ProfileError, read_bytes, path, 4)
            link = Path(tmp) / "link"
            link.symlink_to(path)
            self.assertRaises(OSError, read_bytes, link, 8)
            self.assertRaises(ProfileError, publish, link, b"second")
            special = Path(tmp) / "pipe"
            os.mkfifo(special)
            self.assertRaises(ProfileError, read_bytes, special, 32)
            self.assertEqual(path.read_bytes(), b"first")

    def test_cli_all_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "in.json"
            path.write_bytes(json_bytes(sample().as_record()))

            def launch(*args):
                return subprocess.run([sys.executable, "-m", "tools.aigpu_prof", *args],
                                      capture_output=True, timeout=30, check=False)

            for fmt in ("text", "json", "html", "metrics", "intervals", "trace"):
                extra = ("--clock-hz", "400000000") if fmt == "trace" else ()
                result = launch("show", path, "--format", fmt, *extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout)
            self.assertEqual(launch("show", path, "--out", path).returncode, 2)
            bad = launch("show", path, "--format", "trace")
            self.assertEqual(bad.returncode, 2)
            self.assertIn(b"clock-hz", bad.stderr)
            change = launch("compare", path, path, "--format", "json")
            self.assertEqual(json.loads(change.stdout)["changes"][0]["delta"], 0)
            self.assertEqual(launch("dxa", path).returncode, 2)


class Comparisons(unittest.TestCase):
    def test_relative_and_rank_bounds(self):
        pairs = [(sample(i + 100, key=str(i)), sample(i + 100 + 2*i, key=f"c{i}", variant="fixed"))
                 for i in range(10)]
        report = compare(pairs)
        self.assertEqual(report.differences, ("encoding",))
        metric = report.changes[0]
        self.assertEqual((metric.lower, metric.delta, metric.upper), (2, 9, 16))
        self.assertEqual((metric.unchanged, metric.increased, metric.decreased), (1, 9, 0))
        self.assertIn("median paired", text_comparison(report))
        self.assertRaises(ProfileError, compare, pairs * 2)

    def test_insufficient_samples(self):
        difference = compare([(sample(0), sample(13))]).changes[0]
        self.assertEqual((difference.lower, difference.upper, difference.percent), (None, None, None))

    def test_mismatched_pairs(self):
        base = sample()
        swapped = replace(base, attributes={**base.attributes, "b_sha256": "a" * 64})
        changed = replace(base, attributes={**base.attributes, "elf_sha256": "1" * 64})
        for other in (swapped, changed, replace(base, outcome="failure"), sample(unit="ns")):
            with self.assertRaises(ProfileError):
                compare([(base, other)])
        self.assertEqual(compare([(base, changed)], allow_build_change=True).differences, ("elf_sha256",))
        self.assertRaises(ProfileError, compare, [(base, swapped)], allow_build_change=True)
