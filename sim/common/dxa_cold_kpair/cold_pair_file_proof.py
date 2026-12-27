# SPDX-License-Identifier: Apache-2.0
"""Run a cold-pair file case or recheck its retained bytes with the same oracle.

Only live mode can create a directory, write a file or launch a model. Retained
argv and status are observations, never commands. The outer replay driver also
checks the stage roster, exact build recipe, artifacts and independent digest.
"""

import os
from pathlib import Path
import selectors
import runpy
import subprocess
import time


PROCESS = runpy.run_path(str(Path(__file__).resolve().parents[3] / "sw/common/dxa_process.py"))


STREAM_LIMIT = 65536
CASE_LIMIT_NS = 90_000_000_000


def capture_model(supervisor, directory, name, argv):
    """Bound both raw streams separately, including when cancellation interrupts a child."""
    if not name.isidentifier():
        raise ValueError("invalid file case")
    out, log = directory / (name + ".output"), directory / (name + ".log")
    started = time.monotonic_ns()
    with out.open("xb") as payload, log.open("xb") as audit, selectors.DefaultSelector() as selector:
        with supervisor["supervised"](argv, cwd=directory, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as (process, signals):
            selector.register(process.stdout, selectors.EVENT_READ, payload)
            selector.register(process.stderr, selectors.EVENT_READ, audit)
            while selector.get_map() or process.poll() is None:
                if signals:
                    raise RuntimeError(f"interrupted file case: {name}")
                if time.monotonic_ns() - started >= CASE_LIMIT_NS:
                    raise RuntimeError(f"file case timeout: {name}")
                for key, _ in selector.select(0.1):
                    chunk = os.read(key.fd, 8192)
                    if chunk:
                        if key.data.tell() + len(chunk) > STREAM_LIMIT:
                            raise RuntimeError(f"file case output limit: {name}")
                        key.data.write(chunk)
                    else:
                        selector.unregister(key.fileobj)
            if supervisor["has_children"]():
                raise RuntimeError(f"file case left child processes: {name}")
    elapsed = time.monotonic_ns() - started
    if signals or not 0 < elapsed <= CASE_LIMIT_NS:
        raise RuntimeError(f"interrupted or late file case: {name}")
    return subprocess.CompletedProcess(argv, process.returncode, out.read_bytes(), log.read_bytes()), elapsed


class FileProof:
    def __init__(self, root, retained):
        self.root = root
        self.retained = retained
        self.seen = set()
        if retained is None:
            root.mkdir()
        elif type(retained) is not dict or root.resolve(strict=True) != root or not root.is_dir():
            raise ValueError("expected a retained cold-pair proof directory")

    def read(self, path, limit=8 << 20):
        if path.parent != self.root or path.is_symlink() or not path.is_file():
            raise ValueError(f"missing or indirect file proof: {path}")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"oversized file proof: {path}")
        return data

    def put(self, path, data):
        if path.parent != self.root:
            raise ValueError("file case must stay in its own proof directory")
        if self.retained is None:
            with path.open("xb") as stream:
                stream.write(data)
        elif self.read(path) != data:
            raise ValueError(f"recomputed file proof differs: {path.name}")

    def invoke(self, label, argv, *, code_field="exit_code", group="cases"):
        if label in self.seen or not label.isidentifier():
            raise ValueError("invalid or repeated file case")
        self.seen.add(label)
        data, log = (self.root / (label + suffix) for suffix in (".output", ".log"))
        if self.retained is not None:
            record = self.retained[group][label]
            status = record[code_field]
            if argv != record["argv"] or type(status) is not int:
                raise ValueError(f"retained command differs: {label}")
            stdout, stderr = self.read(data, STREAM_LIMIT), self.read(log, STREAM_LIMIT)
            return subprocess.CompletedProcess(argv, status, stdout, stderr)

        result, _ = capture_model(PROCESS, self.root, label, argv)
        return result

    def receipt(self, text):
        # Reconstruct the complete historical serialization, including nested
        # measurements and checker-computed CPU reference values.
        self.put(self.root / "receipt.json", text.encode("utf-8"))
