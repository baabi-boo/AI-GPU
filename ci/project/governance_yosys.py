# SPDX-License-Identifier: Apache-2.0
"""Bind an absolute Slang-capable Yosys without extending governance PATH."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat

from governance_yosys_release import PIN


VARIABLE = "W15_TEST_YOSYS"
SOURCE = b"""module governance_slang(input logic a, b, output logic y);
  always_comb begin
    y = a ^ b;
    assert(y == (a != b));
    cover(y);
  end
endmodule
"""
READ = "read_slang --top governance_slang governance-slang.sv; prep -top governance_slang; flatten; "
PROVE = ("read_verilog -lib +/simcells.v; design -reset; " + READ +
         "chformal -lower; select -assert-count 1 t:$assert; select -assert-count 1 t:$cover; "
         "chformal -cover -remove; check -assert; sat -verify -prove-asserts")
REJECT = (READ + "chformal -assert -remove; chformal -lower; "
          "select -assert-count 1 t:$cover; select -assert-any t:$assert")
MISSING_ASSERT = "ERROR: Assertion failed: selection is empty: t:$assert\nSelection contains:\n"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def expected(path):
    """Describe the release using only the selected path string and trusted pin."""
    require(type(path) is str and len(path) <= 4096 and re.fullmatch(r"/[A-Za-z0-9_./+()\-]+/bin/yosys", path)
            and str(PurePosixPath(path)) == path and ".." not in PurePosixPath(path).parts
            and not path.startswith("//"), "governance requires an absolute canonical path to bin/yosys")
    return dict(PIN, path=path, data_dir=str(PurePosixPath(path).parents[1] / "share/yosys"),
                probe_sha256=hashlib.sha256(SOURCE).hexdigest())


def _file(path, limit):
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and 0 <= before.st_size <= limit,
            "Yosys input must be a bounded regular file: " + str(path))
    digest = hashlib.sha256()
    size = 0
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(stat.S_ISREG(opened.st_mode) and os.path.samestat(before, opened), "Yosys input changed at open")
        while chunk := stream.read(1024**2):
            size += len(chunk)
            require(size <= limit, "Yosys input exceeded its byte bound")
            digest.update(chunk)
        after = os.fstat(stream.fileno())
    require(size == before.st_size and after.st_ctime_ns == before.st_ctime_ns
            and os.path.samestat(before, path.lstat()), "Yosys input changed while hashing")
    return size, digest.hexdigest()


def live_identity(path):
    """Verify every regular file in share/yosys and the native executable."""
    selection = expected(path)
    binary = Path(path)
    require(binary.resolve(strict=True) == binary and os.access(binary, os.X_OK),
            "governance Yosys path traverses a symlink or is not executable")
    require(_file(binary, PIN["size_bytes"]) == (PIN["size_bytes"], PIN["sha256"]),
            "governance Yosys executable differs from its release pin")
    data = Path(selection["data_dir"])
    require(data.resolve(strict=True) == data and data.is_dir(), "invalid Yosys data directory")
    pending, files = [data], []
    total = entries = 0
    while pending:
        for member in pending.pop().iterdir():
            entries += 1
            require(entries <= 1024 and not member.is_symlink(), "unsafe or oversized Yosys data inventory")
            if member.is_dir():
                pending.append(member)
                continue
            size, digest = _file(member, PIN["data_size_bytes"] - total)
            total += size
            files.append([member.relative_to(data).as_posix(), size, digest])
    body = json.dumps(sorted(files), separators=(",", ":")).encode("utf-8")
    require(len(files) == PIN["data_files"] and total == PIN["data_size_bytes"]
            and hashlib.sha256(body).hexdigest() == PIN["data_sha256"],
            "Yosys data inventory differs from its release pin")
    return selection


def commands(path):
    return [("yosys-version", [path, "-V"]), ("yosys-prove", [path, "-Q", "-T", "-p", PROVE]),
            ("yosys-no-assert", [path, "-q", "-p", REJECT])]


def validate_receipt(report):
    """Inert capability checks for preparation and the live runner."""
    environment = report["environment"]
    path = environment.get(VARIABLE)
    selection = expected(path)
    require(json.dumps(report.get("yosys_selection"), sort_keys=True) == json.dumps(selection, sort_keys=True),
            "governance Yosys identity differs from its release pin")
    expected_commands = commands(path)
    rows = report["commands"][-len(expected_commands):]
    require(len(rows) == len(expected_commands), "incomplete Yosys capability evidence")
    for row, (name, argv) in zip(rows, expected_commands):
        require(type(row) is dict and row.get("name") == name and row.get("argv") == argv
                and row.get("environment") == environment and row.get("cwd") == report.get("output_dir")
                and row.get("timed_out") is False and type(row.get("returncode")) is int
                and row["returncode"] == (1 if name == "yosys-no-assert" else 0)
                and type(row.get("stdout")) is str and type(row.get("stderr")) is str,
                "invalid Yosys command receipt: " + name)
    version, proof, rejection = rows
    require(version["stdout"] == PIN["version"] + "\n" and not version["stderr"],
            "unexpected Yosys version output")
    resource = str(PurePosixPath(path).parent / "../share/yosys/simcells.v")
    markers = ("Executing Verilog-2005 frontend: " + resource + "\n",
               "Executing SLANG frontend.", "Build succeeded: 0 errors, 0 warnings",
               "Found and reported 0 problems.", "Import proof for assert:",
               "SAT proof finished - no model found: SUCCESS!\n")
    require(not proof["stderr"] and all(marker in proof["stdout"] for marker in markers)
            and proof["stdout"].count("SAT proof finished") == 1 and "ERROR:" not in proof["stdout"],
            "Yosys did not prove the checked SystemVerilog assertion")
    require(not rejection["stdout"] and rejection["stderr"] == MISSING_ASSERT,
            "Yosys did not reject the missing assertion for the expected reason")
    return selection
