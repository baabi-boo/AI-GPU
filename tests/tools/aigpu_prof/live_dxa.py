# SPDX-License-Identifier: Apache-2.0
"""Retain and audit real captures from the public INT8 client and a built RTL model."""

import argparse
from pathlib import Path
import subprocess

from tools.aigpu_prof.dxa import capture
from tools.aigpu_prof.dxa_job import Job
from tools.aigpu_prof.records import check, json_bytes, publish
from tools.aigpu_prof.report import html_report


def workload(client, model, root, encoding, m, k, n):
    case = root / f"{encoding}-{m}x{k}x{n}"
    dims = ["--m", str(m), "--k", str(k), "--n", str(n)]
    subprocess.run([client, "example", *dims, "--dir", case, "--seed", "569"], check=True, timeout=30)
    output = case / "C.i32le"
    report = case / "report.json"
    traces = case / "traces"
    matrix = [*dims, "--a", case / "A.i8", "--b", case / "B.i8", "--out", output]
    subprocess.run([client, *matrix, "--model", model, "--report", report, "--encoding", encoding,
                    "--trace-dir", traces], check=True, timeout=610)
    subprocess.run([client, "verify", *matrix, "--seed", "569"], check=True, timeout=30)
    profile = capture(Job.load(report), traces=traces, output=output)
    index = profile.index()
    check(index["checked_output"].value == m * n, "wrong checked result size")
    check(index["committed_ops"].value == 2 * m * k * n, "wrong number of operations")
    check(index["accepted"].value == len(profile.timelines), "missing launch")
    publish(case / "profile.json", json_bytes(profile.as_record(), pretty=True))
    publish(case / "profile.html", html_report(profile))
    print(f"{case.name} replayed {len(profile.timelines)} pairs, {index['cycles'].value} modeled cycles")
    return output.read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("client", "model", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    root = args.out.resolve()
    root.mkdir(mode=0o700)
    for shape in ((3, 7, 3), (5, 17, 6)):
        results = [workload(args.client.resolve(), args.model.resolve(), root, encoding, *shape)
                   for encoding in ("stored", "fixed", "tail")]
        check(len(set(results)) == 1, "compression changed the matrix")


if __name__ == "__main__":
    main()
