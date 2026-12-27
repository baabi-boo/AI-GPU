# SPDX-License-Identifier: Apache-2.0
"""Run a cold-pair file case or recheck its retained bytes with the same oracle.

Only live mode can create a directory, write a file or launch a model. Retained
argv and status are observations, never commands. The outer replay driver also
checks the stage roster, exact build recipe, artifacts and independent digest.
"""

from pathlib import Path
import runpy
import subprocess


PROCESS = runpy.run_path(str(Path(__file__).resolve().parents[3] / "sw/common/dxa_process.py"))


class FileProof:
    def __init__(self, root, retained):
        self.root = root
        self.retained = retained
        self.seen = set()
        if retained is None:
            root.mkdir()
        elif type(retained) is not dict or root.resolve(strict=True) != root or not root.is_dir():
            raise ValueError("expected a retained cold-pair proof directory")

    def read(self, path):
        if path.parent != self.root or path.is_symlink() or not path.is_file():
            raise ValueError(f"missing or indirect file proof: {path}")
        return path.read_bytes()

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
            return subprocess.CompletedProcess(argv, status, self.read(data), self.read(log))

        with PROCESS["supervised"](argv, cwd=self.root, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE) as (process, signals):
            stdout, stderr = process.communicate(timeout=90)
            leftover = PROCESS["has_children"]()
        self.put(log, stderr)
        self.put(data, stdout)
        if signals or leftover:
            raise RuntimeError(f"interrupted or incomplete file case: {label}")
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)

    def receipt(self, text):
        # Reconstruct the complete historical serialization, including nested
        # measurements and checker-computed CPU reference values.
        self.put(self.root / "receipt.json", text.encode("utf-8"))
