# SPDX-License-Identifier: Apache-2.0
"""Out-of-tree Vortex builds against an explicitly prebuilt, read-only SimX runtime."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import sys

from ..bundle import read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from .plan import PROFILE
from .process import Deadline, InvocationError, invoke
from .records import CHECKS, PROFILE_FILE, ROOT, VALIDATOR_FILES


NATIVE = Path(__file__).resolve().parent / "native"
VALIDATE = NATIVE.parent / "records.py"
MAKEFILE = NATIVE / "program.mk"
MAX_RECORD = 1 << 20
RUNTIME_FILES = (
    "sw/kernel/libvortex2.a",
    "sw/runtime/libvortex.so",
    "sw/runtime/libvortex-simx.so",
    "sw/runtime/libsimx.so",
)
BUILD_FILES = (
    "sw/VX_config.h",
    "sw/VX_types.h",
)
SOURCE_FILES = (
    "VX_config.toml",
    "ci/gen_config.py",
    "tests/regression/common.mk",
    "sw/runtime/include/vortex2.h",
    "sw/kernel/include/vx_spawn2.h",
    "sw/kernel/include/vx_intrinsics.h",
    "sw/kernel/include/vx_barrier.h",
    "sw/kernel/include/vx_dxa.h",
    "sw/kernel/scripts/vxbin.py",
    "sw/kernel/scripts/kernel_startup.sh",
    "sw/kernel/scripts/link64.ld",
    "sw/kernel/src/vx_start.S",
)
TOOL_FILES = (
    "llvm-vortex/bin/clang++",
    "llvm-vortex/bin/llvm-objdump",
    "llvm-vortex/bin/llvm-objcopy",
    "libc64/lib/libm.a",
    "libc64/lib/libc.a",
    "libcrt64/lib/baremetal/libclang_rt.builtins-riscv64.a",
)
SUPPORT = {
    **{f"validation/{name}": CHECKS / name for name in VALIDATOR_FILES},
    "validation/records.py": VALIDATE,
    "validation/profile.json": PROFILE_FILE,
    **{f"native/{name}": NATIVE / name for name in (
        "abi.hpp", "dxa.hpp", "numeric.hpp", "device.hpp", "lowp.hpp", "mx.hpp", "program.mk", "runner.cpp",
    )},
}


def sha256(data: bytes | bytearray) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_file(path: Path) -> str:
    path = path.resolve(strict=True)
    if not path.is_file():
        raise InvalidIR(f"missing native dependency {path}")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        digest = hashlib.file_digest(stream, "sha256")
        after = os.fstat(stream.fileno())
    if before.st_size != after.st_size or before.st_ctime_ns != after.st_ctime_ns:
        raise InvalidIR(f"native dependency changed while hashing {path}")
    return digest.hexdigest()


def _directory(root: str | Path) -> Path:
    path = Path(root).resolve(strict=True)
    if not path.is_dir() or not re.fullmatch(r"[/A-Za-z0-9_.+-]+", str(path)):
        raise InvalidIR("expected a build directory representable in the Vortex make recipes")
    if path.is_relative_to(ROOT):
        raise InvalidIR("configure a separate out-of-tree build")
    return path


def _configured(build: Path) -> Path:
    config = read_file(build / "config.mk", limit=MAX_RECORD).decode("utf-8")

    def setting(key: str) -> str:
        fields = re.findall(rf"^{key}[ \t]*\?=[ \t]*([^ \t\n]+)[ \t]*$", config, flags=re.MULTILINE)
        if len(fields) != 1:
            raise InvalidIR(f"{build}: missing or repeated configure setting {key}")
        return fields[0]

    if setting("PROFILE") != PROFILE or setting("XLEN") != "64":
        raise InvalidIR(f"{build}: configure with --xlen=64 --profile={PROFILE}")
    if setting("VORTEX_HOME") != str(ROOT):
        raise InvalidIR(f"{build}: configured from another source root")
    return _directory(setting("TOOLDIR"))


def supporting_sources() -> dict[str, bytes]:
    """Archive the exact shared validator, local dependencies and native launch ABI."""
    return {name: read_file(path, limit=MAX_RECORD) for name, path in SUPPORT.items()}


@dataclass(frozen=True, slots=True)
class Records:
    runtime_root: str
    runtime: bytes
    model: bytes
    application: bytes

    def __post_init__(self):
        if (type(self.runtime_root) is not str or not self.runtime_root.startswith("/")
                or not re.fullmatch(r"[/A-Za-z0-9_.+-]{1,4096}", self.runtime_root)):
            raise InvalidIR("invalid runtime root in compiler records")
        for data in (self.runtime, self.model, self.application):
            if type(data) is not bytes or not 0 < len(data) <= MAX_RECORD:
                raise InvalidIR("invalid compiler record length")

    def files(self) -> dict[str, bytes]:
        return {
            "records/runtime.stamp": self.runtime,
            "records/model.stamp": self.model,
            "records/application.stamp": self.application,
        }

    def verify(self, deadline: Deadline) -> dict[str, str]:
        payload = {
            "runtime_root": self.runtime_root,
            "runtime": self.runtime.decode("utf-8"),
            "model": self.model.decode("utf-8"),
            "application": self.application.decode("utf-8"),
        }
        try:
            checked = invoke("compiler records", (sys.executable, "-I", "-B", str(VALIDATE)),
                             ROOT, deadline, stdin=encode_json(payload), limit=MAX_RECORD)
        except InvocationError as exc:
            raise InvalidIR(str(exc)) from exc
        result = decode_json(checked)
        if not isinstance(result, dict) or result.get("VX_PROFILE") != PROFILE:
            raise InvalidIR("unrecognized compiler configuration")
        return result


@dataclass(frozen=True, slots=True)
class Identity:
    """Content identities of the files used to build an application."""

    files: tuple[tuple[str, str], ...]

    def __post_init__(self):
        if (not isinstance(self.files, tuple) or tuple(sorted(self.files)) != self.files
                or len(self.files) != len(dict(self.files))):
            raise InvalidIR("noncanonical build identity")
        expected = {
            *("source/" + name for name in SOURCE_FILES),
            *("runtime/" + name for name in RUNTIME_FILES),
            *("generated/" + name for name in BUILD_FILES),
            *("tools/" + name for name in TOOL_FILES),
            "tools/make", "tools/g++", "tools/readelf",
        }
        if set(dict(self.files)) != expected:
            raise InvalidIR("unexpected build dependencies")
        for _, digest in self.files:
            if type(digest) is not str or not re.fullmatch("[0-9a-f]{64}", digest):
                raise InvalidIR("malformed build dependency digest")

    @classmethod
    def parse(cls, data) -> Identity:
        if type(data) is not dict:
            raise InvalidIR("build identity must be a mapping")
        return cls(tuple(sorted(data.items())))

    def digest(self) -> str:
        return sha256(encode_json(dict(self.files)))

    def compare(self, other: Identity):
        if self == other:
            return
        different = [name for name, digest in self.files if dict(other.files).get(name) != digest]
        raise InvalidIR(f"native build dependency mismatch: {', '.join(different)}")


@dataclass(frozen=True, slots=True)
class Environment:
    """Configured application tree and matching prebuilt runtime tree."""

    build: Path
    runtime: Path

    def __post_init__(self):
        object.__setattr__(self, "build", _directory(self.build))
        object.__setattr__(self, "runtime", _directory(self.runtime))

    @classmethod
    def open(cls, build: str | Path, runtime: str | Path | None = None) -> Environment:
        return cls(Path(build), Path(runtime if runtime is not None else build))

    def identify(self) -> Identity:
        tools = _configured(self.build)
        if _configured(self.runtime) != tools:
            raise InvalidIR("application and runtime were configured with different toolchains")
        for name in BUILD_FILES:
            if _hash_file(self.build / name) != _hash_file(self.runtime / name):
                raise InvalidIR(f"generated header mismatch for {name}")
        for name in ("ci/gen_config.py", "tests/regression/common.mk"):
            if _hash_file(self.build / name) != _hash_file(ROOT / name):
                raise InvalidIR(f"stale generated recipe {name}, rerun configure")
        files = {}
        for label, directory, names in (
            ("tools", tools, TOOL_FILES),
            ("generated", self.build, BUILD_FILES),
            ("runtime", self.runtime, RUNTIME_FILES),
            ("source", ROOT, SOURCE_FILES),
        ):
            for name in names:
                files[f"{label}/{name}"] = _hash_file(directory / name)
        for name in ("make", "g++", "readelf"):
            program = shutil.which(name)
            if not program:
                raise InvalidIR(f"required build tool {name} missing")
            files[f"tools/{name}"] = _hash_file(Path(program))
        return Identity.parse(files)

    def new_job(self, prefix: str):
        import tempfile
        return tempfile.TemporaryDirectory(prefix=prefix, dir=self.build)

    def records(self, job: Path) -> Records:
        folder = self.runtime / "sw/runtime"
        return Records(
            str(self.runtime),
            read_file(folder / "simx_rt_config.stamp", limit=MAX_RECORD),
            read_file(folder / "simx_config.stamp", limit=MAX_RECORD),
            read_file(job / "config.stamp", limit=MAX_RECORD),
        )

    def make(self, job: Path, deadline: Deadline, *, kernel: bool, runner: bool) -> bytes:
        if not (kernel or runner):
            raise InvalidIR("no compilation targets selected")
        if not job.is_relative_to(self.build) or job == self.build or job != job.resolve(strict=True):
            raise InvalidIR("compile in an isolated application job directory")
        goals = ("kernel.vxbin", "kernel.dump") if kernel else ()
        if runner:
            goals += ("runner",)
        # Mark the prebuilt kernel archive as old. No runtime or kernel
        # dependency is ever rebuilt by the application invocation.
        command = (
            "make", "-j1", "--no-print-directory", "-f", str(MAKEFILE),
            f"--old-file={self.runtime / 'sw/kernel/libvortex2.a'}",
            f"ROOT_DIR={self.build}", f"SIM_BUILD={self.runtime}", *goals,
        )
        return invoke("RV64 compilation", command, job, deadline)

    def launch(self, job: Path, runner: Path, deadline: Deadline) -> bytes:
        return invoke("SimX", (str(runner),), job, deadline, extra={
            "LD_LIBRARY_PATH": str(self.runtime / "sw/runtime"),
            "VORTEX_DRIVER": "simx",
        })
