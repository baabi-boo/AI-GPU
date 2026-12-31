# SPDX-License-Identifier: Apache-2.0
"""Build a local Linux PyTorch dispatch plugin without modifying the Python installation."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


class BuildError(RuntimeError):
    pass


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _version(path):
    info = subprocess.run([str(path), "--version"], check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    return info.stdout.strip().splitlines()[0]


def _write(path, contents):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        f.write(contents)
    Path(f.name).replace(path)


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, UnicodeError, ValueError):
        return {}


def _inside(path, root):
    return path == root or root in path.parents


@dataclass(frozen=True)
class Toolchain:
    compiler: Path
    release: str
    torch: str
    installation: Path
    abi: int
    machine: str

    @classmethod
    def detect(cls, compiler=None):
        import torch

        if not sys.platform.startswith("linux"):
            raise BuildError("the PyTorch device extension currently targets Linux")
        name = compiler if compiler is not None else os.environ.get("CXX", "c++")
        resolved = shutil.which(name)
        if not resolved:
            raise BuildError(f"cannot locate C++ compiler {name!r}")
        root = Path(torch.__file__).resolve().parent
        required = ("include/torch/library.h", "include/ATen/detail/PrivateUse1HooksInterface.h",
                    "lib/libc10.so", "lib/libtorch_cpu.so", "lib/libtorch.so")
        for item in required:
            if not (root / item).is_file():
                raise BuildError(f"missing PyTorch development file {root/item}")
        compiler = Path(resolved).absolute()
        abi = int(torch._C._GLIBCXX_USE_CXX11_ABI)
        return cls(compiler, _version(compiler), str(torch.__version__), root, abi, platform.machine())

    def identity(self):
        return {"compiler": str(self.compiler), "release": self.release, "torch": self.torch,
                "installation": str(self.installation), "abi": self.abi, "machine": self.machine}

    def compile_flags(self, root, mode):
        flags = {"debug": ["-O0", "-g1"], "release": ["-O1", "-DNDEBUG"]}[mode]
        include = self.installation / "include"
        return ["-std=c++17", "-fPIC", "-fvisibility=hidden", "-fvisibility-inlines-hidden",
                "-ffp-contract=off", "-pthread", "-Wall", "-Wextra", "-Werror",
                f"-D_GLIBCXX_USE_CXX11_ABI={self.abi}", *flags, "-isystem", str(include),
                "-isystem", str(include / "torch/csrc/api/include"), "-I", str(root / "sw/libs")]

    def link_flags(self):
        lib = self.installation / "lib"
        return ["-fPIC", "-shared", "-pthread", "-Wl,--no-undefined", "-Xlinker", "-rpath",
                "-Xlinker", str(lib), "-L", str(lib), "-ltorch_cpu", "-ltorch", "-lc10"]


class Builder:
    """Use an out-of-tree object cache with per-file dependency records."""

    def __init__(self, output, *, toolchain=None, mode="release", force=False, verbose=False):
        self.source = Path(__file__).resolve().parent / "csrc"
        self.root = self.source.parents[2]
        self.output = Path(output).resolve()
        if _inside(self.output, self.root):
            raise BuildError("select a build directory outside the source checkout")
        if mode not in ("debug", "release"):
            raise BuildError("expected debug or release mode")
        self.tools = toolchain or Toolchain.detect()
        self.mode = mode
        self.force = force
        self.verbose = verbose
        self.objects = self.output / ("objects-" + mode)
        self.plugin = self.output / "libaigpu_torch.so"
        self.receipt = self.output / "aigpu_torch.json"
        self.flags = self.tools.compile_flags(self.root, mode)
        self._digests = {}

    def _execute(self, arguments):
        command = [str(self.tools.compiler), *map(str, arguments)]
        if self.verbose:
            print(shlex.join(command), file=sys.stderr, flush=True)
        result = subprocess.run(command, cwd=self.output)
        if result.returncode:
            raise BuildError(f"compiler returned {result.returncode} for {command[-1]}")

    def _inputs(self, paths):
        values = {}
        for name in paths:
            path = Path(name).resolve()
            if path not in self._digests:
                self._digests[path] = _digest(path)
            values[str(path)] = self._digests[path]
        return values

    def _match(self, record, source, obj):
        if self.force or not obj.is_file() or record.get("tools") != self.tools.identity():
            return False
        if record.get("flags") != self.flags or record.get("source") != str(source):
            return False
        inputs = record.get("inputs")
        if not isinstance(inputs, dict) or str(source) not in inputs:
            return False
        try:
            return _digest(obj) == record.get("object") and self._inputs(inputs) == inputs
        except (FileNotFoundError, IsADirectoryError):
            return False

    def _dependencies(self, source, dependencies):
        raw = dependencies.read_text().replace("\\\n", " ")
        target, separator, content = raw.partition(":")
        if target != source.stem or not separator:
            raise BuildError(f"invalid dependency record for {source}")
        names = [name.replace("$$", "$") for name in shlex.split(content)]
        paths = [self.output / name for name in names]
        inputs = self._inputs(paths)
        if str(source) not in inputs:
            raise BuildError(f"compiler did not record {source}")
        return inputs

    def _compile(self, source, temporary):
        obj = self.objects / (source.stem + ".o")
        manifest = obj.with_suffix(".json")
        previous = _read(manifest)
        if self._match(previous, source, obj):
            return obj, previous, True
        pending = temporary / obj.name
        dependencies = pending.with_suffix(".d")
        start = time.monotonic_ns()
        emit = ["-MT", source.stem, "-MF", dependencies]
        # Snapshot project headers before compiling. A digest first read
        # after compilation can describe a newer header than the object.
        self._execute([*self.flags, "-MM", *emit, source])
        inputs = self._dependencies(source, dependencies)
        self._execute([*self.flags, "-MMD", *emit, "-c", source, "-o", pending])
        if self._dependencies(source, dependencies) != inputs or any(
                _digest(Path(path)) != digest for path, digest in inputs.items()):
            raise BuildError(f"dependencies changed while compiling {source}")
        record = {"tools": self.tools.identity(), "flags": self.flags, "source": str(source),
                  "inputs": inputs, "object": _digest(pending), "duration_ns": time.monotonic_ns() - start}
        pending.replace(obj)
        _write(manifest, json.dumps(record, indent=2, sort_keys=True) + "\n")
        return obj, record, False

    def _build(self, temporary):
        self._digests.clear()
        sources = sorted(self.source.glob("*.cpp"))
        if not sources:
            raise BuildError("no device extension sources found")
        initial = self._inputs(sources)
        files = []
        units = {}
        hits = []
        for source in sources:
            obj, record, reused = self._compile(source, temporary)
            files.append(obj)
            units[source.name] = record["object"]
            if reused:
                hits.append(source.name)
        flags = self.tools.link_flags()
        before = _read(self.receipt)
        recipe = {"units": units, "flags": flags, "mode": self.mode, "tools": self.tools.identity()}
        use = (not self.force and len(hits) == len(files) and before.get("recipe") == recipe
               and self.plugin.is_file() and before.get("sha256") == _digest(self.plugin))
        pending = temporary / self.plugin.name
        if not use:
            self._execute([*files, *flags, "-o", pending])
        digests = self._digests
        self._digests = {}
        if (sorted(self.source.glob("*.cpp")) != sources or self._inputs(sources) != initial
                or self._inputs(digests) != {str(k): v for k, v in digests.items()}):
            raise BuildError("extension sources changed during the build")
        if not use:
            pending.replace(self.plugin)
        report = {"library": str(self.plugin), "sha256": _digest(self.plugin), "recipe": recipe,
                  "reused": hits, "relinked": not use}
        _write(self.receipt, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def build(self):
        import fcntl

        self.objects.mkdir(parents=True, exist_ok=True)
        with (self.output / "aigpu_torch.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with tempfile.TemporaryDirectory(dir=self.output, prefix="torch-") as folder:
                return self._build(Path(folder))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=Path.cwd() / "torch-plugin")
    p.add_argument("--compiler", help="path to one C++ compiler")
    p.add_argument("--mode", choices=("debug", "release"), default="release")
    p.add_argument("--force", action="store_true", help="recompile all translation units")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)
    try:
        builder = Builder(args.output, toolchain=Toolchain.detect(args.compiler), mode=args.mode,
                          force=args.force, verbose=args.verbose)
        result = builder.build()
        print(json.dumps(result, sort_keys=True))
        return 0
    except (BuildError, OSError, ImportError, subprocess.SubprocessError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
