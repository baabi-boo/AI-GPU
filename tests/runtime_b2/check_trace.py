# SPDX-License-Identifier: Apache-2.0
"""Verify the live C++ host timeline through an independent JSON decoder."""

import json
from pathlib import Path
import subprocess
import sys


def unique(fields):
    result = {}
    for key, value in fields:
        if key in result:
            raise ValueError(f"duplicate trace field {key}")
        result[key] = value
    return result


def check(condition):
    if not condition:
        raise ValueError("inconsistent host timeline")


def main():
    binary = Path(sys.argv[1]).resolve(strict=True)
    data = subprocess.check_output([str(binary), "--json"], timeout=60)
    trace = json.loads(data, object_pairs_hook=unique)
    check(set(trace) == {"schema", "clock", "context", "jobs"})
    check(trace["schema"] == "aigpu.b2.host-trace.v1")
    check(trace["clock"] == "host_steady_ns" and trace["context"] > 0)
    jobs = trace["jobs"]
    check([j["job"] for j in jobs] == list(range(1, 13)))
    check({j["priority"] for j in jobs} == {"low", "high"})
    check({j["worker"] for j in jobs} == {0, 1, 2})
    check({j["stream"] for j in jobs} == {1, 2})
    check(sum(j["bytes_read"] for j in jobs) == 96)
    check(sum(j["bytes_written"] for j in jobs) == 128)
    fields = {"job", "stream", "worker", "kind", "priority", "label_hex",
              "queued_ns", "start_ns", "finish_ns", "bytes_read", "bytes_written",
              "dependencies", "hazards", "status", "cause", "origin"}
    for job in jobs:
        check(set(job) == fields)
        check(job["queued_ns"] <= job["finish_ns"])
        if job["worker"]:
            check(job["queued_ns"] <= job["start_ns"] <= job["finish_ns"])
        else:
            check(job["start_ns"] == 0)
        if job["status"] == "cancelled":
            check(bytes.fromhex(job["label_hex"]) == b'quote" slash\\ newline\n byte\xff')
        if job["status"] == "dependency_failed":
            check(job["cause"] == "backend_error" and job["origin"] == 7)
    print("runtime_b2 trace JSON: PASS")


if __name__ == "__main__":
    main()
