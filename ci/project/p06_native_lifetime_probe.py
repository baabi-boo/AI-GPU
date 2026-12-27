# SPDX-License-Identifier: Apache-2.0
"""Validate the explicitly pinned lifetime producer before a live pending probe.

The caller selects the source, build and evidence directory. Report paths are
compared with those selections. Only inert evidence under the selected
directory is read, and recorded commands are never run.
"""

from baseline_inventory import hash_artifacts
from baseline_process import LIMITATIONS as PROCESS_LIMITATIONS
from p06_replay import COMMAND_FIELDS
from baseline_packet_io import MAX_FILES, MAX_TOTAL_BYTES, PacketReader, load_json_bytes
import p06_managed_preflight_contract as preflight
from p06_managed_preflight_contract import digest, fields, fixed, require, uint
import p06_managed_preflight_execute as producer
from p06_managed_preflight_replay import REPORT_FIELDS, RUNNER_HELPERS, VARIANT_FIELDS
from p06_managed_preflight_replay_build import BACKEND_STAMPS
import p06_native_lifetime_contract as lifetime
import p06_native_lifetime_records as records


HELPERS = sorted((*RUNNER_HELPERS, *(name for name in lifetime.SOURCE_FILES if name.endswith(".py"))))
MAX_LIFETIME_MEMBERS = 4096
LIFETIME_FIELDS = REPORT_FIELDS | {
    "preflight_contract_snapshot", "preflight_contract_sha256", "native_lifetime_passed",
}
BUILD_COMMANDS = (
    "configure", "header", "cpp-header-reproduce", "verilog-header-reproduce",
    "expected-flags", "expected-expanded-header", "backend", "application",
    "runtime-header", "backend_cpp-header", "kernel-header", "host-header",
)


def _matches(row, expected, label):
    require(type(row) is dict and expected.keys() <= row.keys(), label + ": required fields absent")
    for key, value in expected.items():
        fixed(row[key], value, label + "." + key)


def _limits(report):
    budget = report["budget"]
    times = budget["timeouts_seconds"]
    for n, maximum in (("build", 1800), ("run", 180)):
        uint(times[n], n + " timeout", minimum=1)
        require(times[n] <= maximum, n + " timeout exceeds producer bound")
    uint(budget["jobs"], "build jobs", minimum=1)
    require(budget["jobs"] <= 2, "build jobs exceed producer bound")
    fixed(times, {"configure": min(120, times["build"]), "build": times["build"], "run": times["run"]},
          "producer command timeouts")
    fixed(budget, dict(preflight.BUDGET, jobs=budget["jobs"], timeouts_seconds=times), "lifetime budget")
    return times


def _command_evidence(row, *, native, times, environment):
    name = row["id"]
    fields(row, COMMAND_FIELDS | {"native_process"}, "command " + name)
    argv = row["argv"]
    require(type(argv) is list and len(argv) >= 2 and all(
        type(value) is str and value and "\x00" not in value for value in argv), name + ": invalid command argv")
    preflight.absolute_path(argv[0], name + " executable")
    preflight.absolute_path(row["cwd"], name + " cwd")
    timeout = times["run"] if native else 30
    if name.endswith("-configure"):
        timeout = times["configure"]
    elif name.endswith(("-backend", "-application")):
        timeout = times["build"]
        fmt = name.split("-")[1]
        flags = "-DITYPE=" + fmt + " -DOTYPE=fp32 -DKUNROLL=1 " + producer.build_records.GUARD_FLAG
        environment = dict(environment, CONFIGS=flags, PERF="1")
    elif name.endswith("-header-reproduce"):
        environment = dict(environment, XLEN="64")
    if not native:
        fixed(row["environment"], environment, name + " environment")
    _matches(row, {"outcome": "pass", "reason": None, "exit_code": 0, "timeout_seconds": timeout,
        "process_started": True, "cleanup_complete": True, "native_process": native,
        "limitations": list(PROCESS_LIMITATIONS), "log": "logs/" + name + ".log"}, name)
    duration = row["duration_seconds"]
    require(type(duration) in (int, float) and 0 <= duration <= timeout + 10, name + ": invalid command duration")
    for key, bound in (("peak_rss_bytes", "max_rss_bytes"), ("log_size_bytes", "max_log_bytes")):
        uint(row[key], key)
        require(row[key] <= producer.BUDGET[bound], name + ": command exceeds " + bound)


def _commands(report, plan):
    times = _limits(report)
    environment = report["environment"]
    require(type(environment) is dict and environment.get("THREADS") == "1"
            and all(type(v) is str for v in environment.values()), "missing lifetime environment")
    ids = ["version-" + name for name in (
        "gpp", "gcc", "make", "python3", "executing_python", "clang", "riscv-gcc")]
    process_ids = [row["id"] for row in plan]
    last = {}
    for variant, fmt in zip(report["variants"], preflight.FORMATS):
        name = "simx-" + fmt
        processes = [row["id"] for row in plan if row["format"] == fmt]
        fields(variant, VARIANT_FIELDS, name)
        _matches(variant, {"id": name, "backend": "simx", "format": fmt, "outcome": "pass",
            "process_ids": processes, "artifacts_after": variant["artifacts_before"],
            "backend_build_command": name + "-backend", "application_build_command": name + "-application"}, name)
        digest(variant["build_binding_sha256"], "build binding")
        macros = variant["header_macros"]
        require(type(macros) is dict and macros, name + ": missing header macros")
        backend = dict(macros, PERF_ENABLE="1", **{key + "_DISABLE": "1" for key in producer.DISABLED},
                       **{producer.build_records.GUARD: "1"})
        fixed(variant["expected_backend_header_macros"], backend, name + " backend header macros")
        expanded = variant["expected_expanded_header_macros"]
        require(type(expanded) is dict and expanded, name + ": missing expanded header macros")
        effective = {role: {"command_id": name + "-" + role + "-header",
                            "macros": backend if role == "backend_cpp" else expanded}
                     for role in ("runtime", "backend_cpp", "kernel", "host")}
        fixed(variant["effective_headers"], effective, name + " effective headers")
        ids.extend(name + "-" + suffix for suffix in BUILD_COMMANDS)
        ids.extend(processes)
        last[processes[-1]] = name
    fixed([row["id"] for row in report["commands"]], ids, "lifetime commands")
    logs, checks = [], []
    for row in report["commands"]:
        name = row["id"]
        _command_evidence(row, native=name in process_ids, times=times, environment=environment)
        logs.append({"path": row["log"], "size_bytes": row["log_size_bytes"], "sha256": row["log_sha256"]})
        checks.extend(["before-command-" + name, "after-command-" + name])
        if name in process_ids:
            checks.append("after-process-" + name)
        if name in last:
            checks.append("after-variant-" + last[name])
    fixed(report["raw_logs"], logs, "lifetime raw logs")
    fixed([row["label"] for row in report["stability_checks"]], checks, "lifetime stability checks")


def _retained(report):
    rows = [report["source_before"], report["preflight_contract_snapshot"], report["contract_snapshot"],
            report["fixture_snapshot"], *report["retained_sources"], report["tools_before"],
            report["dependencies_before"], *report["retained_dependency_payloads"]]
    payloads = list(report["retained_dependency_payloads"])
    for variant in report["variants"]:
        configured = (*producer.base.GENERATED, *producer.base.COPIED,
                      producer.APP + "/Makefile", producer.APP + "/backend.mk")
        backend = (*configured, producer.HEADER_PROBE, *BACKEND_STAMPS)
        frozen = (*backend, producer.APP + "/config.stamp")
        artifacts = {row["path"]: row for row in variant["artifacts_before"]}
        expected = [{"stage": stage, "files": _prefix([artifacts[key] for key in sorted(names)],
                     variant["id"] + "/" + stage)}
                    for stage, names in (("configured", configured), ("backend", backend), ("frozen", frozen))]
        fixed(variant["retained_builds"], expected, "retained builds")
        for stage in variant["retained_builds"]:
            rows.extend(stage["files"])
        payloads.extend(variant["retained_binary_payloads"])
        rows.extend([*variant["retained_binary_payloads"], variant["binding"]])
        for process in report["processes"]:
            if process["format"] == variant["format"]:
                rows.extend([process["binding"], process["retained_observation"]])
    rows.extend([report["source_after"], report["tools_after"], report["dependencies_after"]])
    fixed(report["retained_files"], rows, "complete lifetime evidence")
    rows.extend(report["raw_logs"])
    require(len(rows) <= MAX_LIFETIME_MEMBERS, "too many lifetime evidence members")
    total = 0
    for row in rows:
        fields(row, ("path", "sha256", "size_bytes"), "retained identity")
        digest(row["sha256"], "retained digest")
        uint(row["size_bytes"], "retained size")
        require(row["size_bytes"] <= producer.MAX_PAYLOAD_FILE_BYTES, "oversized lifetime evidence member")
        total += row["size_bytes"]
    require(total <= MAX_TOTAL_BYTES and len({row["path"] for row in rows}) == len(rows),
            "lifetime evidence exceeds byte budget or repeats a path")
    fixed(report["retained_payload_bytes"], sum(row["size_bytes"] for row in payloads), "binary payload size")
    require(report["retained_payload_bytes"] <= producer.MAX_PAYLOAD_BYTES, "oversized lifetime binary payloads")


def validate_report(report):
    """Require the complete ordinary lifetime population, including the supplement."""
    fields(report, LIFETIME_FIELDS, "native lifetime report")
    contract = preflight.load_contract()
    plan = preflight.process_plan(contract)
    _matches(report, {"schema_version": lifetime.SCHEMA_VERSION, "scope": lifetime.SCOPE,
        "contract_id": lifetime.CONTRACT_ID, "contract_sha256": lifetime.contract_hash(),
        "interpreter": {"version": [3, 12, 14], "implementation": "CPython", "platform": "linux"},
        "payload_limits": {"per_file_bytes": producer.MAX_PAYLOAD_FILE_BYTES, "total_bytes": producer.MAX_PAYLOAD_BYTES},
        "preflight_contract_sha256": producer.qualification_id(contract), "native_execution": "run",
        "reason": None, "failures": [], "expected_counts": lifetime.COMPLETE_COUNTS,
        "completed_counts": lifetime.COMPLETE_COUNTS, "expected_processes": plan,
        "profile_sha256": producer.PROFILE_SHA256, "kernel_source_sha256": producer.KERNEL_SHA256,
        "warm_contract_sha256": preflight.WARM_CONTRACT_SHA256,
        "source_stable": True, "tools_stable": True, "dependencies_stable": True, "retained_files_stable": True,
        "unresolved_obligations": list(lifetime.UNRESOLVED_OBLIGATIONS),
        "limitations": [*producer.LIMITATIONS, *lifetime.LIMITATIONS]}, "native lifetime report")
    try:
        processes, variants = report["processes"], report["variants"]
        require(type(variants) is list and len(variants) == len(preflight.FORMATS)
                and type(processes) is list and len(processes) == len(plan),
                "lifetime process or variant inventory is incomplete")
        _commands(report, plan)
        commands = {row["id"]: row for row in report["commands"]}
        for row, planned in zip(processes, plan):
            build = variants[preflight.FORMATS.index(planned["format"])]
            _matches(row, dict(planned, outcome="pass", command_id=planned["id"],
                build_binding_sha256=build["build_binding_sha256"], log="logs/" + planned["id"] + ".log"),
                "lifetime process")
            digest(row["execution_binding_sha256"], "process binding")
            root = preflight.absolute_path(build["build_dir"], "build directory")
            app = root + "/" + producer.APP
            _matches(commands[row["id"]], {"cwd": app, "argv": [
                app + "/ai_counter_preflight", lifetime.APP_FLAG, "--policy", row["policy"],
                "--module", app + "/kernel.vxbin", "--qualification-id", row["execution_binding_sha256"],
                "--sample-id", row["sample_id"], "--pair-index", str(row["pair_index"]), "--phase", row["phase"]],
                "environment": dict(report["environment"], VORTEX_DRIVER="simx", LD_LIBRARY_PATH=root + "/sw/runtime")},
                "lifetime process command")
            fields(row["observation"], ("warm", "witness", "lifetime"), "lifetime observations")
            identity = lifetime.process_identity(planned["format"], planned["policy"], row["execution_binding_sha256"])
            _matches(row["observation"]["lifetime"], identity, "lifetime witness")
        fixed(producer.completion_counts(processes), lifetime.COMPLETE_COUNTS, "observed lifetime population")
        _retained(report)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as error:
        raise ValueError("malformed native lifetime evidence") from error


def inventory(directory, report):
    """Rehash all retained files and logs with no-follow reads and bounded batches."""
    rows = report["retained_files"] + report["raw_logs"]
    actual = []
    for start in range(0, len(rows), MAX_FILES):
        with PacketReader(directory) as reader:
            for row in rows[start:start + MAX_FILES]:
                actual.append(reader.identity(row["path"], limit=row["size_bytes"]))
    fixed(actual, rows, "retained lifetime bytes")
    return actual


def _prefix(rows, prefix):
    return [dict(row, path="artifacts/" + prefix + "/" + row["path"]) for row in rows]


def _check_process(reader, row, planned, command, binding, contract, warm):
    name = planned["id"]
    expected = {key: binding[key] for key in (
        "contract_id", "contract_sha256", "lifetime_contract", "preflight_contract_sha256")}
    expected.update(build_binding_sha256=row["build_binding_sha256"], build=binding, process=planned)
    identity = producer.qualification_id(expected)
    fixed(row["execution_binding_sha256"], identity, name + " execution binding")
    fixed(row["binding"]["path"], "snapshots/" + name + "-binding.json", name + " binding path")
    fixed(reader.read_json(row["binding"]["path"]), expected, name + " binding")
    text = reader.read_bytes(row["log"], limit=producer.BUDGET["max_log_bytes"]).decode("utf-8")
    observed = records.verify_output(text, contract=contract, case=binding["case"], fmt=row["format"],
        policy=row["policy"], binding_id=identity, sample_id=row["sample_id"], process_id=name,
        expected_libraries=binding["expected_loaded_libraries"])
    fixed(row["observation"], observed, name + " observations")
    fixed(row["retained_observation"]["path"], "snapshots/" + name + "-observation.json", name + " observation path")
    fixed(reader.read_json(row["retained_observation"]["path"]), observed, name + " retained observations")
    fixed(row["process_duration_seconds"], command["duration_seconds"], name + " observed duration")
    producer.validate_process_duration(observed["warm"], command["duration_seconds"], warm)


def _build_recipe(reader, variant, commands, source, build, tools, tool_dir, jobs):
    """Derive each non-native command from trusted selections and retained logs.

    Only the expected-flags transcript supplies variable preprocessor flags.
    Compare strings with evidence, never execute a command from the packet.
    """
    def check(suffix, argv, cwd=build):
        name = variant["id"] + "-" + suffix
        _matches(commands[name], {"argv": list(map(str, argv)), "cwd": str(cwd)}, name + " command")

    def output(suffix):
        name = variant["id"] + "-" + suffix
        return reader.read_bytes("logs/" + name + ".log", limit=producer.BUDGET["max_log_bytes"]).decode("utf-8")

    check("configure", [source / "configure", "--xlen=64", "--profile=p02-tfr",
                        "--osversion=ubuntu/focal", "--tooldir=" + tool_dir])
    compiler = tools["g++"]["path"]
    preprocess = [compiler, "-E", "-dM", "-x", "c++"]
    tail = ["-include", build / "sw/VX_config.h", "/dev/null"]
    check("header", [*preprocess, "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", *tail])
    fixed(variant["header_macros"], producer.validate_header_macros(output("header")), "initial header macros")
    generator = [tools["python3"]["path"], source / "ci/gen_config.py",
                 "--config=" + str(source / "VX_config.toml"), "--profile=p02-tfr"]
    for language, filename in (("cpp", "VX_config.h"), ("verilog", "VX_config.vh")):
        check(language + "-header-reproduce", [*generator, "--format=" + language,
              "--output=" + str((build / producer.HEADER_PROBE).parent / filename)])
    check("expected-flags", [*generator, "--xlen=64", "--format=cflags",
          "--cflags=-DITYPE=" + variant["format"] + " -DOTYPE=fp32 -DKUNROLL=1 -DVX_CFG_XLEN=64"])
    flags = producer._stamp_flags(output("expected-flags"), "independently generated preflight flags")
    require(flags and all(flag.startswith("-D") for flag in flags), "invalid lifetime flags")
    check("expected-expanded-header", [*preprocess, *flags,
          *("-D" + name + "_DISABLE" for name in producer.DISABLED), *tail])
    fixed(variant["expected_expanded_header_macros"],
          dict(producer.validate_header_macros(output("expected-expanded-header")), **{producer.build_records.GUARD: "1"}),
          "expanded header macros")
    make = [tools["make"]["path"], "--no-print-directory", "-j" + str(jobs), "THREADS=1", "CXX=" + compiler]
    runtime, app = build / "sw/runtime", build / producer.APP
    check("backend", [*make, "CC=" + tools["gcc"]["path"], "DESTDIR=" + str(runtime),
          "-f", app / "backend.mk", runtime / "libvortex-simx.so"], runtime / "simx")
    check("application", [*make, "--output-sync=target", "all"], app)
    fixed(sorted(row["role"] for row in variant["compiler_records"]),
          ["backend_cpp", "host", "kernel", "runtime"], "compiler roles")
    for row in variant["compiler_records"]:
        check(row["role"] + "-header", *producer.effective_header_command(compiler, build, row))


def validate_inputs(report, *, directory, source, build, selected_source, tools, dependencies):
    """Reconnect both bindings and all four transcripts to the selected clean source."""
    _matches(report["paths"], {"source": str(source), "work": str(build.parent), "output": str(directory)},
             "lifetime producer paths")
    helpers = hash_artifacts(source, HELPERS)
    fixed(report["loaded_helpers"], helpers, "lifetime producer helpers")
    fixed(selected_source, producer.source_snapshot(source, helpers, extra_source_files=lifetime.SOURCE_FILES),
          "complete lifetime source")
    fixed(report["retained_sources"], _prefix(selected_source["files"], "source"), "retained source coverage")
    fixed(report["retained_dependency_payloads"], _prefix(dependencies, "dependencies"), "retained dependencies")
    fixed(report["corpus"], hash_artifacts(source, producer.base.CORPUS), "lifetime corpus")
    stable = {}
    for key, value in (("source", selected_source), ("tools", tools), ("dependencies", dependencies)):
        stable[key + "_sha256"] = producer.qualification_id(value)
        fixed(report[key + "_after"], dict(report[key + "_before"], path="snapshots/" + key + "-after.json"),
              key + " stability")
    for row in report["stability_checks"]:
        _matches(row, stable, "lifetime input stability")
    contract = preflight.load_contract(source)
    warm = producer.warm_contract.load_contract(source)
    cases = preflight.select_cases(contract, source)
    commands = {row["id"]: row for row in report["commands"]}
    jobs = report["budget"]["jobs"]
    tool_dir = preflight.absolute_path(report["paths"]["tools"], "managed tool directory")
    environment = producer.clean_environment({"work": build.parent, "host_bin": report["paths"]["host_bin"]}, jobs)
    fixed(report["environment"], environment, "lifetime producer environment")
    for key in ("g++", "gcc", "make", "python3", "executing_python", "clang", "riscv-gcc"):
        name = "version-" + key.replace("+", "p")
        _matches(commands[name], {"argv": [tools[key]["path"], "--version"], "cwd": str(build.parent)},
                 name + " command")
    with PacketReader(directory) as reader:
        fixed(report["fixture_snapshot"]["path"], "snapshots/selected-fixtures.json", "selected fixtures path")
        raw = reader.read_bytes(report["fixture_snapshot"]["path"])
        fixed(load_json_bytes(b'{"cases":' + raw + b'}'), {"cases": cases}, "selected fixtures")
        for key, name, expected in (("contract_snapshot", "contract", lifetime.contract()),
                                    ("preflight_contract_snapshot", "preflight-contract", contract)):
            fixed(report[key]["path"], "snapshots/" + name + ".json", name + " path")
            fixed(reader.read_json(report[key]["path"]), expected, name + " snapshot")
        for variant, case in zip(report["variants"], cases):
            name = variant["id"]
            root = build.parent / name
            fixed(variant["build_dir"], str(root), name + " build path")
            _build_recipe(reader, variant, commands, source, root, tools, tool_dir, jobs)
            fixed(variant["artifacts_before"], hash_artifacts(root, producer.artifacts(root)), name + " artifacts")
            fixed(variant["retained_binary_payloads"], _prefix(hash_artifacts(root, producer.BINARY_FILES),
                  name + "/binaries"), name + " retained binaries")
            fixed(variant["expected_loaded_libraries"], producer.expected_libraries(source, root), name + " libraries")
            fixed(variant["binding"]["path"], "snapshots/" + name + "-build-binding.json", name + " binding path")
            binding = reader.read_json(variant["binding"]["path"])
            fixed(variant["build_binding_sha256"], producer.qualification_id(binding), name + " build identity")
            expected = {key: report[key] for key in (
                "contract_id", "contract_sha256", "preflight_contract_sha256", "corpus", "loaded_helpers",
                "profile_sha256", "kernel_source_sha256", "warm_contract_sha256", "unresolved_obligations",
                *lifetime.FALSE_CLAIMS)}
            expected.update({key: variant[key] for key in (
                "format", "backend", "compiler_records", "model_build_records", "host_build_records",
                "effective_headers", "generated_identity", "expected_loaded_libraries")})
            expected.update(lifetime_contract=lifetime.contract(), case=case, source=selected_source, tools=tools,
                dependencies=dependencies, artifacts=variant["artifacts_before"], simulation_workers=1,
                performance_environment={"PERF": "1"})
            fixed(binding, expected, name + " build binding")
            for row, planned in zip(report["processes"], report["expected_processes"]):
                if row["format"] == variant["format"]:
                    _check_process(reader, row, planned, commands[row["id"]], binding, contract, warm)
