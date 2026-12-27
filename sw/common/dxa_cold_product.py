# SPDX-License-Identifier: Apache-2.0
"""Host-side compilation roles for the experimental cold K-pair composition."""

import hashlib
from pathlib import Path
import re
import struct


CPP_UNITS = (
    Path("sw/runtime/common/dxa_cold_kpair_client.cpp"),
    Path("sim/common/dxa_cold_kpair/dxa_cold_kpair_sim_runner.cpp"),
    Path("sim/common/dxa_cold_kpair/dxa_cold_kpair_sim_main.cpp"),
    Path("sim/common/dxa_guarded/dxa_hbm_phy_media.cpp"),
)
CLIENT_INCLUDE = Path("sw/runtime/include")

# Verilator 5.050 inputs reported by the translated product. Paths are
# relative to its installation prefix. The DE fixtures pin these independently.
VERILATOR_INPUTS = {
    "bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
}

VERILATOR_VERSION = b"Verilator 5.050 2026-07-01 rev v5.050\n"
VERILATOR_WRAPPER = "fb2cc573b1055cf096c90e1efc9966fe56bdb4b265c83590cf2a49f7a0defcdf"


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def split_objects(text, model):
    """Recover the 5.050 split object order without executing generated make code."""
    groups = {}
    for line in text.replace("\\\n", " ").splitlines():
        if not line.startswith(("VM_CLASSES_", "VM_SUPPORT_", "VM_GLOBAL_")):
            continue
        key, op, *values = line.split()
        _require(op == "+=" and key not in groups, "duplicate or invalid split class list")
        groups[key] = values
    order = ("VM_CLASSES_FAST", "VM_SUPPORT_FAST", "VM_CLASSES_SLOW", "VM_SUPPORT_SLOW")
    _require(groups.keys() == set(order) | {"VM_GLOBAL_FAST", "VM_GLOBAL_SLOW"}, "incomplete split class lists")
    models = [name for group in order for name in groups[group]]
    runtime = groups["VM_GLOBAL_FAST"] + groups["VM_GLOBAL_SLOW"]
    _require(models and models[0] == model and len(models) == len(set(models))
            and all(re.fullmatch(re.escape(model) + r"(?:_[a-zA-Z0-9_]+)?", name) for name in models)
            and runtime == ["verilated", "verilated_threads"], "wrong split archive ownership")
    return {name: ["obj/" + unit + ".o" for unit in units]
            for name, units in (("model", models), ("runtime", runtime))}


def _file_symbol(stream, table, length, path):
    """Check the original STT_FILE role in each pinned x86-64 GNU relocatable."""
    sections = list(struct.iter_unpack("<IIQQQQIIQQ", table))
    symbols = [row for row in sections if row[1] == 2]  # SHT_SYMTAB
    _require(len(symbols) == 1, f"expected a symbol table: {path.name}")
    sym = symbols[0]
    _require(sym[9] == 24 and sym[5] >= 48 and sym[5] % 24 == 0
             and sym[4] + sym[5] <= length and 0 < sym[6] < len(sections),
             f"invalid symbol table: {path.name}")
    strings = sections[sym[6]]
    _require(strings[1] == 3 and strings[4] + strings[5] <= length, f"invalid string table: {path.name}")
    stream.seek(sym[4] + 24)
    name, info, other, index, value, size = struct.unpack("<IBBHQQ", stream.read(24))
    unit = path.with_suffix(".cpp").name.encode() + b"\0"
    _require((info, other, index, value, size) == (4, 0, 0xfff1, 0, 0)
             and 0 < name <= strings[5] - len(unit), f"invalid file symbol: {path.name}")
    stream.seek(strings[4] + name)
    _require(stream.read(len(unit)) == unit, f"wrong linked object file symbol: {path.name}")


def _direct(path):
    _require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_size > 0,
             f"missing or indirect compiler input: {path}")
    return path


def _object(path, seen):
    with _direct(path).open("rb") as stream:
        raw = stream.read(64)
        _require(len(raw) == 64 and raw[:7] == b"\x7fELF\x02\x01\x01", f"missing linked object: {path.name}")
        kind, machine, version = struct.unpack_from("<HHI", raw, 16)
        offset, = struct.unpack_from("<Q", raw, 40)
        size, _, count, entry, sections, names = struct.unpack_from("<6H", raw, 52)
        length = path.stat().st_size
        _require((kind, machine, version, size, count, entry) == (1, 62, 1, 64, 0, 64)
                 and 0 < names < sections and 64 <= offset and offset + sections * entry <= length,
                 f"expected a relocatable host object: {path.name}")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        _require(digest not in seen, f"aliased linked object: {path.name}")
        seen.add(digest)
        stream.seek(offset)
        _file_symbol(stream, stream.read(entry * sections), length, path)
    return digest


def check_split_object(path, dependency, unit, seen):
    """Require a distinct relocatable and one rule for that exact retained source."""
    # These -MMD files have continuations, no phony targets or secondary rules.
    rules = dependency.replace("\\\n", " ").splitlines()
    _require(len(rules) == 1 and rules[0].count(":") == 1
             and rules[0].split()[:2] == [path.name + ":", unit],
             f"wrong dependency ownership: {path.name}")
    _direct(path.parent / unit)
    return _object(path, seen)


def _digest(path):
    with _direct(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def generated_units(directory, model):
    obj = directory / "obj"
    classes = _direct(obj / (model + "_classes.mk"))
    _require(classes.stat().st_size <= 4 << 20, "oversized generated class list")
    units = split_objects(classes.read_text(), model)
    names = {str(Path(name).with_suffix(".cpp")) for name in units["model"]}
    _require({str(path.relative_to(directory)) for path in obj.glob("*.cpp")} == names,
             "incomplete or extra generated source")
    return {name: _digest(directory / name) for name in sorted(names)}


def compiler_inputs(directory, model, members):
    """Bind both sides of compilation and the exact objects read by the linker."""
    failed = directory / "build-failure.json"
    _require(not failed.exists() and not failed.is_symlink(), "residual build failure")
    result = generated_units(directory, model)
    expected = {str(Path(name).with_suffix(".o")) for name in result}
    _require(expected | {"obj/verilated.o", "obj/verilated_threads.o"} == set(members),
             "split inventory differs from generated translation units")
    seen = set()
    for name in [*members, *(role.stem + ".o" for role in CPP_UNITS)]:
        result[name] = _object(directory / name, seen)
    for archive in ("obj/" + model + "__ALL.a", "obj/libverilated.a"):
        result[archive] = _digest(directory / archive)
    return result


# Transcript of the pinned stock 5.050 rule. These words are only compared
# with already executed commands. This verifier never adds compiler options.
_SPLIT_OPTIONS = (
    "-DVERILATOR=1 -DVM_COVERAGE=0 -DVM_SC=0 -DVM_TIMING=0 -DVM_TRACE=0 -DVM_TRACE_FST=0 "
    "-DVM_TRACE_VCD=0 -DVM_TRACE_SAIF=0 -DVM_VPI=0 -faligned-new -fcf-protection=none "
    "-Wno-bool-operation -Wno-int-in-bool-context -Wno-shadow -Wno-sign-compare "
    "-Wno-subobject-linkage -Wno-tautological-compare -Wno-uninitialized "
    "-Wno-unused-but-set-parameter -Wno-unused-but-set-variable -Wno-unused-parameter -Wno-unused-variable"
).split()


def _translation_report(data, units):
    # The version is fixed. Resource measurements are not golden values.
    lines = data.splitlines()
    decimal = r"[0-9]+\.[0-9]{3}"
    _require(len(lines) == 3 and lines[0] == "- V e r i l a t i o n   R e p o r t: " + VERILATOR_VERSION.decode().strip()
             and re.fullmatch(rf"- Verilator: Built from {decimal} MB sources in [1-9][0-9]* modules, "
                              rf"into {decimal} MB in {units} C\+\+ files needing {decimal} MB", lines[1])
             and re.fullmatch(rf"- Verilator: Walltime {decimal} s \(elab={decimal}, cvt={decimal}, bld={decimal}\); "
                              rf"cpu {decimal} s on 1 threads; allocated {decimal} MB", lines[2]),
             "unexpected Verilator translation report")


def _split_log(data, obj, model, include, units):
    lines = data.splitlines()
    # Direct invocations outside the replay's --no-print-directory can
    # include the GNU Make entering/leaving pair around the same compile.
    banner = re.fullmatch(r"(make(?:\[[0-9]+\])?): Entering directory " + re.escape(f"'{obj}'"),
                          lines[0] if lines else "")
    if banner:
        _require(lines[-1] == f"{banner[1]}: Leaving directory '{obj}'", "wrong split build directory")
        lines = lines[1:-1]
    ordered = [(name, key) for key in ("model", "runtime") for name in units[key]]
    _require(len(lines) == len(ordered) + 1 and lines[-1].split() ==
             ["rm", "libverilated.verilator_deplist.tmp", model + "__ALL.verilator_deplist.tmp"],
             "incomplete split compiler log")
    for (name, key), line in zip(ordered, lines[:-1], strict=True):
        path = Path(name)
        source = path.with_suffix(".cpp").name
        if key == "runtime":
            source = str(include / source)
        expected = ["/usr/bin/g++", "-Os" if key == "runtime" else "-O0", "-I.", "-MMD",
                    "-I" + str(include), "-I" + str(include / "vltstd"), *_SPLIT_OPTIONS,
                    "-MF", path.with_suffix(".d").name, "-MT", path.name, "-c", "-o", path.name, source]
        _require(line.split() == expected, f"split compiler command differs: {name}")


def check_compiler_logs(directory, model, verilator):
    """The builder and replayer require the same complete, diagnostic-free transcript."""
    for name in ["link", *("compile-" + p.stem for p in CPP_UNITS)]:
        path = directory / (name + ".log")
        _require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_size == 0,
                 f"unexpected compiler or linker output: {name}")

    def read(name):
        path = _direct(directory / name)
        _require(path.stat().st_size <= 32 << 20, f"oversized build output: {name}")
        return path.read_text()

    obj = directory / "obj"
    units = split_objects(read("obj/" + model + "_classes.mk"), model)
    _translation_report(read("product-translate.log"), len(units["model"]))
    include = verilator.parents[1] / "share/verilator/include"
    _split_log(read("compile-product-rtl.log"), obj, model, include, units)
