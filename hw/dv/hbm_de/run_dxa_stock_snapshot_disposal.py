#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh, optional stock-DXA failed-source snapshot disposal qualification."""

import argparse
import json
import re
import subprocess
import sys
import tarfile
from hashlib import sha256
from pathlib import Path
from types import FunctionType

ROOT = Path(__file__).resolve().parents[3]
DV = "hw/dv/hbm_de"
RTL = "hw/rtl/dxa/v2"
SCRIPTS = "hw/scripts"
RUNNER = f"{DV}/run_dxa_stock_snapshot_disposal.py"
ANCESTOR = f"{DV}/run_dxa_stock_abort_tombstone.py"
ANCESTOR_SHA = "0b40bf87231e37f1c468368e6d156fa06e3660dff8845dff22196c40321090ae"
ANCESTOR_GIT = "e95e85353033443613164a5652120b05e3f5a68e"
PARENT = "39fb9348bfd0d6ad6dbb7d24e648b1802fadd3ff"
TARGET = (
    "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_"
    "abort_tombstone_snapshot_disposal"
)
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p122"
CPP = "tb_stock_snapshot_disposal.cpp"
OWNER = f"{RTL}/VX_dxa_source_snapshot_disposal_owner.sv"
OLD_OWNER = f"{RTL}/VX_dxa_stock_abort_retire_owner.sv"
OLD_OWNER_GIT = "d215368a4342088b792c3f5d881969c7f4e82815"
OLD_BUFFER = f"{RTL}/VX_dxa_v2_guarded_source_read_buffer.sv"
BUFFER = "VX_dxa_v2_guarded_source_read_buffer_abort_disposal.sv"
GENERATORS = {
    "buffer": f"{SCRIPTS}/derive_p122_guarded_snapshot_disposal.py",
    "top": f"{SCRIPTS}/derive_p122_stock_snapshot_top.py",
    "board": f"{SCRIPTS}/derive_p122_stock_snapshot_board.py",
    "cpp": f"{DV}/derive_p122_stock_snapshot_cpp.py",
}
PROJECT_STEPS = tuple("derive-p122-" + role for role in GENERATORS)
MODES = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
}
EXPECTED_OPENS = {"git": 179, "generated": 17, "tool": 3}
EXPECTED_GENERATION = (45, 78, 46, 82)  # ancestor/final generated directories and files
COUNTS = ("snapshot_error_paid", "snapshot_dispose", "snapshot_dispose_ack", "snapshot_dispose_results")
DEPS = {"driver", "unity", "verilated", "verilated_threads"}
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Reference hashes only, never an input archive or executable to this gate.
# Four measured modes; separate lower unit, causal mutants and late DCR are not counted.
DIRECT = json.loads(r'''{
  "source": "e018ca182fada0cbf1fda531f67c71dd5d298913",
  "tree": "6e41342ff0d56d120e66dfc4717c18c7d8a6edb7",
  "parent": "39fb9348bfd0d6ad6dbb7d24e648b1802fadd3ff",
  "source_mapping": "The measured hardened R2 native build used private paths. The P122 direct candidate binds byte-identical mounted assets and an additional excluded lower test fixture. This named gate regenerates all dependencies instead of running the reference.",
  "assets": {
    "hw/scripts/derive_p122_guarded_snapshot_disposal.py": [
      "8d105e84f5d63062a067181acb5c21b74835223a",
      "3c678abdf908cb2a12a18a4e8e0971de6ccf53d46589f19f93e84ef3435f1a60"
    ],
    "hw/scripts/derive_p122_stock_snapshot_top.py": [
      "73a07af60618d121bb1aa9cc0414ed33956da8f4",
      "062eb428738dc24405a24dbdff0024dcc354d1fa2d30bcf63c5c42b23d57b282"
    ],
    "hw/scripts/derive_p122_stock_snapshot_board.py": [
      "31cfb6caec7f7b1280110e7e3fbb7a764dd8b388",
      "ec7268394f149028d69a4adbcd172b83b658dff6a14bd122aaf7a777b031dec8"
    ],
    "hw/dv/hbm_de/derive_p122_stock_snapshot_cpp.py": [
      "9c775dfff21542a62a8bbf01fc49d1ae4dd8ebe8",
      "ecd306f5e84bd50523414524031ae7335e3d53cedfaefddd761326b9e6982b14"
    ],
    "hw/rtl/dxa/v2/VX_dxa_source_snapshot_disposal_owner.sv": [
      "045cbb5815cae9ece70fd581462597e13ab6b646",
      "1bbe9c788e51a99c40a296b7309aa25130cfcfe3af1f4eeeeb63526e2c495497"
    ]
  },
  "source_ledger": "39dbbe804bc70ed7a8fc16d6beab4dd4316e9106cb3a79a0d7099e9654b335f0",
  "recipe": {
    "buffer": {
      "file": "VX_dxa_v2_guarded_source_read_buffer_abort_disposal.sv",
      "stdout": {
        "edits": 5,
        "input": "001b68ed4cf746e6c07d33c4906acc805fd486cd428928f5bd5b2c53f17f3ce2",
        "inverse": true,
        "output": "4dde90b9c0d61bd61f8029f30634187d988fddbb0b2b0ab8e4942919d58184ce"
      },
      "stdout_sha256": "016da540ab2d60d74d60041e0aba16412ebc2e2096a26fc57ed9742fb922f187"
    },
    "top": {
      "file": "VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_snapshot_disposal.sv",
      "stdout": {
        "edits": 6,
        "input": "3b2d88ab1a2197f3c0e1b23a153dd36fe05fb790183d4b4ecaacb3a379192dc3",
        "inverse": true,
        "output": "3d641b799658f2252c1294e1b0a579c9456c1026c2c64c532cee9cef529203ac"
      },
      "stdout_sha256": "837c1c106b129c336c4d064d9c08d120b3cedee39c7eac744419eb06c9c5a5e7"
    },
    "board": {
      "file": "tb_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_snapshot_disposal_top.sv",
      "stdout": {
        "edits": 5,
        "input": "07f1657ae281b67abf1e4c49f2ca800efdae24b33ea6f97e7ef72a6e621e3b84",
        "inverse": true,
        "output": "14c0f75c252f83b2e8d14b373f9177196b586fd5f326e150f2fec51e480a8dd4"
      },
      "stdout_sha256": "c6be7d12616b0a2c29db9f23771841a53fe3a762af60d492fa8d87ebb9885f45"
    },
    "cpp": {
      "file": "tb_stock_snapshot_disposal.cpp",
      "input": "caa60c5dd5ab5875a2170b4aa0d8d568fd408ec11955197ffc2744bb7cb28a96",
      "output": "65af06c8f2a525755468a1e55d184404655e7a227f9342d78634e73698bb2415",
      "stdout_sha256": "3b9ddc14575f94d53bd5125004b152e0be278505e83875a997c9c50b95288d16"
    }
  },
  "ordered_hdl_sha256": "a38c61237f4cb0e6da77c9c44ebbf1a2a8f41bc0b85298f4b34fafbe5d93a6c5",
  "ordered_includes": [
    "configured/hw",
    "hw/rtl",
    "hw/rtl/libs",
    "hw/rtl/interfaces",
    "hw/rtl/mem",
    "hw/rtl/vm",
    "hw/rtl/cache",
    "hw/rtl/fpu",
    "hw/rtl/core",
    "hw/rtl/dxa",
    "hw/rtl/dxa/v2"
  ],
  "explicit_hdl": 63,
  "opened_count": 199,
  "role_counts": {
    "tool": 3,
    "git": 179,
    "generated": 17
  },
  "opened_ledger": "ff9cd6e57cf1ad7806154b91049cbb61acc6248702ad3cf62137c7fdeb66c5bd",
  "header_sha256": "7a0c8b3ad321f67b8a84e5533f6f647dbcca27d1c3dd91433fe1ab3416df6be5",
  "model_inventory_sha256": "150ad87cfa7fa4ce1aa67a6aba43a2cb823a65907ce5ac196483174b8d23054f",
  "model_artifact_count": 104,
  "binary_sha256": "fc8720ee2745492bc8a4c72294f9d38c3cbec1b619a31d952794dd0a689e7cb9",
  "actual_verfiles_sha256": "9be23bacd7739d9400e585daefc53b16d7e2e9c72ffeb2197df8fe73e17c57a1",
  "direct_archive_sha256": "13fbd4985c3b5269ebafe83935b23989d4eb1115dbc47c423a4ba1b0f2b3d15b",
  "direct_archive_member_count": 119,
  "direct_archive_members_sha256": "30d6647894f4bf3673fe2c0a6fa261fddab91a12a7397cf33914b560372b9a91",
  "direct_archive_manifest_sha256": "c3103fa6e1ac573a9f2043ab639a941b45afff9d52faa46fc970254e3c1357f3",
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "compile_log_sha256": "0e8c0ad09951b792b2dae6a9ed5f956abf836532d3f543caef0dcc02e4c09785",
  "min_sampled_free_bytes": 11142303744,
  "max_sampled_logical_bytes": 133596386,
  "direct_deps": {
    "driver": "0db167e13df6b7cdd7ff3923e54f3835208b0aa860753aa64a2d6556722bfe98",
    "unity": "9878b700f0c3362227f88e24a88e952617daa016af1719affa410c238528f4c4",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "normalized_deps": {
    "driver": "4fc34070c5f629f7465a55ed7ec68b1540b5df82f57f09c0b9bc7acc712bf809",
    "unity": "c3812b9575606ac9e2b23a35cd147b555317c430464c09c6acdac43a18765c3c",
    "verilated": "dde37fc45e4baacc62b83d3ebda8d6657f2e85d5a06fd9479e8250fd701b4fd5",
    "verilated_threads": "31b08dbfcc3a7b02bbc27f98458de1f3b3e00d21f52fbc6a5e9534cee836d039"
  },
  "dep_count": {
    "driver": 7,
    "unity": 95,
    "verilated": 12,
    "verilated_threads": 7
  },
  "warning_blocks": [
    "91f28a06efafb34c84766154c3b36ee8d2449b159b3368d800382f27a761b7ea",
    "be9b2c7e440d932172c9ca90fee0f14ee32fe350971a1916582edac13565f711",
    "bb85c660c7f1afc9447384bae6aa1b9773c22c4931a862b1def15f0973c4df26",
    "c9a71c918ec7b35429a9a3bb9ea2c869654f51c41cfbc06d9a9968c3236bcaac",
    "a52a5cfdd871b3d4eab3c6d5ce11c720e5a346af47d16325fa79a9f98dc00b8a",
    "56fce9ff6e12d7e45aa3a18ef2f7b1b97fc0b00a65bbb20d9e7f14f5e477035e",
    "84b226565280fc73d2ecce0a74a0a5bca766dbd7c667f64cef0c5b0210fb7eb7",
    "445f86ef7cfa7a3be6b52a61ae94ac9923074ab50e6ee2c598121c7482a109f1",
    "1ad1391b23053ef60f7abbfd982631f93ac6498a50956a7009ff5d4959173cf1",
    "fd6335192458099429d371a159e92d2fe22c88e1b7fb65c341f5622022e1bd26",
    "f85cba37ad674a1c709330587bd950544aed782233677fe0ed1e2c04bf79ba73"
  ],
  "native_checks": 401368,
  "modes": {
    "mounted": {
      "argv": [],
      "checks": 190990,
      "cycles": 3119,
      "exit_code": 0,
      "stdout_sha256": "884194630cc6ac116e3ae3f900a405d9fc6196436f2770fac2bbf0997a51ffcb"
    },
    "upper_b_audit_mismatch": {
      "argv": [
        "--upper-b-audit-mismatch"
      ],
      "checks": 112189,
      "cycles": 1886,
      "exit_code": 0,
      "stdout_sha256": "a7e1b8157f8cdd9e3cbafa4e3e288008fe672321f69a9a7e330f4adb6b18b341"
    },
    "upper_b_read_media_error": {
      "argv": [
        "--upper-b-read-media-error"
      ],
      "checks": 94464,
      "cycles": 1583,
      "exit_code": 0,
      "stdout_sha256": "bd0240f8bf1e8f38526453d947301a79fbe7aeae42f178a359b6962f6745f06c"
    },
    "wrong_first": {
      "argv": [
        "--wrong-first"
      ],
      "checks": 3725,
      "cycles": 64,
      "exit_code": 0,
      "stdout_sha256": "c58f0b5bce1a4aea13f9e78957fc7acb2f4f4a6d2e12e4022ff6b76362f7c2cf"
    }
  },
  "direct_exit_ledger_sha256": "83ad33213bc897d5fe5d91439a432a38a1adfe187d72057c6b247350b40ca9ea",
  "active_generated_roles": [
    "configured/hw/VX_config.vh",
    "configured/hw/VX_types.vh",
    "p102-filter/VX_hbm3e_guarded_exchange_burst_write_filter.sv",
    "p105-prod/VX_dxa_v2_guarded_host_loan_pair_bind_resident128.sv",
    "p120-lower/VX_bar_unit_reserved_discard.sv",
    "p120-lower/VX_warp_shared_unit_reserved_discard.sv",
    "p120-route/VX_core_guarded_role_failure_discard.sv",
    "p120-route/VX_dxa_v2_guarded_role_island_failure_discard.sv",
    "p120-route/VX_scheduler_failure_discard.sv",
    "p121/VX_dxa_v2_rv64_guarded_role_pair_service_abort_tombstone.sv",
    "p121/VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard_abort_tombstone.sv",
    "p121/VX_dxa_v2_rv64_guarded_role_txbar_endpoint_abort_tombstone.sv",
    "p122/VX_dxa_v2_guarded_source_read_buffer_abort_disposal.sv",
    "p122/VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_snapshot_disposal.sv",
    "p122/tb_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_snapshot_disposal_top.sv",
    "p91-prod/VX_hbm3e_banked_guarded_rs_span_service.sv",
    "p94-prod/VX_hbm3e_axi_u64_guarded_addr26.sv"
  ]
}''')


class GateError(RuntimeError):
    """A frozen input or fresh result does not qualify this mounted gate."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    return sha256(body).hexdigest()


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P121 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published P121 policy changed")
    old = {"__file__": str(path), "__name__": "_p122_private_p121_workflow"}
    # Compile the authenticated bytes themselves, not a second path read.
    exec(compile(body, str(path), "exec", dont_inherit=True), old)
    require(old["ROOT"] == ROOT and old["RUNNER"] == ANCESTOR and old["MODES"] == MODES,
            "different qualified P121 policy or mode contract")
    p120 = old["old_workflow"]()
    require(p120["git_blob"](path) == ANCESTOR_GIT, "wrong exact P121 policy Git object")
    return old, p120, old["measured_seal"](p120)


def measured_seal(old):
    d = DIRECT
    hashes = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256",
              "model_inventory_sha256", "binary_sha256", "actual_verfiles_sha256",
              "direct_archive_sha256", "direct_exit_ledger_sha256", "direct_archive_members_sha256",
              "direct_archive_manifest_sha256", "compile_log_sha256", "strict_driver_log_sha256")
    require(all(HEX.fullmatch(d.get(key, "")) for key in hashes)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["explicit_hdl"] == 63 and d["opened_count"] == 199
            and d["role_counts"] == EXPECTED_OPENS and d["warning_blocks"] == list(old["WARNING_BLOCKS"])
            and d["min_sampled_free_bytes"] >= old["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= old["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"],
            "unbound mounted reference inputs, diagnostics or resources")
    require(d["active_generated_roles"] == sorted(set(d["active_generated_roles"]))
            and len(d["active_generated_roles"]) == EXPECTED_OPENS["generated"]
            and {f"{DIR}/{name}" for name in (BUFFER, "VX_" + TARGET + ".sv", TOP + ".sv")}
            <= set(d["active_generated_roles"])
            and set(d["assets"]) == {OWNER, *GENERATORS.values()}
            and all(len(stamps) == 2 and OID.fullmatch(stamps[0]) and HEX.fullmatch(stamps[1])
                    for stamps in d["assets"].values())
            and set(d["recipe"]) == GENERATORS.keys()
            and all(d[key].keys() == DEPS for key in ("dep_count", "direct_deps", "normalized_deps"))
            and all(HEX.fullmatch(stamp) for key in ("direct_deps", "normalized_deps") for stamp in d[key].values()),
            "unbound mounted source or compiler dependency reference")
    require(tuple(d["modes"]) == tuple(MODES)
            and all(entry["argv"] == list(MODES[key]) and entry["exit_code"] == 0
                    and entry["checks"] > 0 and entry["cycles"] > 0 and HEX.fullmatch(entry["stdout_sha256"])
                    for key, entry in d["modes"].items())
            and sum(entry["checks"] for entry in d["modes"].values()) == d["native_checks"],
            "unsealed or incomplete mounted mode reference")
    return d


def source_inventory(old, p120, p121_direct, p112, p106, p105, direct):
    policies, _, old_files, old_seen = old["source_inventory"](p120, p112, p106, p105, p121_direct)
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 266 and RUNNER not in old_seen
            and old_seen.keys().isdisjoint(additions), "changed or aliased P121 source scope")
    pins = old_seen | {name: stamps[1] for name, stamps in additions.items()}
    files = old_files | {name: p105["canonical"](ROOT / name) for name in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 271 and len(seen) == len(files) == 272
            and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(p120["git_blob"](files[name]) == stamps[0] for name, stamps in additions.items())
            and p120["git_blob"](files[OLD_OWNER]) == OLD_OWNER_GIT
            and p105["ledger"](pins) == direct["source_ledger"], "new or inherited source bytes changed")
    return policies, pins, files, seen


def probes(old, p120, p112, p106, p105, p103, out, rs, receipt, phase):
    probe, inherited = old["probes"](p120, p112, p106, p105, p103, out, rs, receipt, phase)
    split = inherited.index("lint")
    require(len(inherited) == 86 and split == 74
            and inherited[split - len(old["PROJECT_STEPS"]):split] == old["PROJECT_STEPS"]
            and inherited[split:split + 4] == ("lint", "translate", "strict-driver", "compile")
            and inherited[-4:] == ("git-root-after", "git-head-after", "git-status-after", "git-index-after"),
            "changed inherited subprocess boundaries")
    plan = (*inherited[:split], *PROJECT_STEPS, *inherited[split:])
    require(len(plan) == len(set(plan)) == 90, "ambiguous fresh mounted command plan")
    probe.plan = plan
    return probe, plan


def prepare(old, p120, p121_direct, p112, p106, p105, project, pins, policies, direct):
    base, includes, old_cpp, inherited_opens, wsu, core = old["prepare"](
        p120, p112, p106, p105, project, pins, policies, p121_direct
    )
    require(len(base) == len(set(base)) == 61 and len(inherited_opens) == 16
            and (len(project.generated), len(project.generated_ledger())) == EXPECTED_GENERATION[:2],
            "wrong fresh P121 preparation scope")
    prior = project.out / old["DIR"]
    inputs = {
        "buffer": (ROOT / OLD_BUFFER, BUFFER),
        "top": (prior / ("VX_" + old["TARGET"] + ".sv"), "VX_" + TARGET + ".sv"),
        "board": (prior / (old["TOP"] + ".sv"), TOP + ".sv"),
        "cpp": (old_cpp, CPP),
    }
    outdir = project.out / DIR
    outdir.mkdir()
    expected = {}
    for (role, (source, filename)), step in zip(inputs.items(), PROJECT_STEPS, strict=True):
        bound = direct["recipe"][role]
        require(filename == bound["file"], "wrong projected role filename")
        source = p105["canonical"](source)
        if role == "cpp":
            input_sha, output_sha = bound["input"], bound["output"]
        else:
            record = bound["stdout"]
            input_sha, output_sha = record["input"], record["output"]
            require(set(record) == {"input", "output", "edits", "inverse"}
                    and type(record["edits"]) is int and record["edits"] > 0 and record["inverse"] is True,
                    "unbound exact inverse receipt")
        require(p105["digest"](source) == input_sha and HEX.fullmatch(output_sha), "unbound projection input")
        raw = project.probe.step(step, (project.python, "-B", ROOT / GENERATORS[role], source, outdir / filename),
                                 timeout=35, exact_stdout=bound["stdout_sha256"])
        if role == "cpp":
            require(raw == output_sha + "\n", "changed exact P122 C++ projection receipt")
        else:
            require(json.loads(raw) == bound["stdout"], "changed exact P122 inverse projection receipt")
        expected[filename] = output_sha
    fresh = project.remember(outdir, expected)
    swaps = {inputs[key][0]: fresh[inputs[key][1]] for key in ("top", "board")}
    require(len(swaps) == 2 and swaps.keys() <= set(base) and swaps.keys() <= set(inherited_opens)
            and ROOT / OLD_BUFFER in base and ROOT / OLD_OWNER in base,
            "unbound P121 projection substitution or omitted historical ordered input")
    # Both old tracked declarations remain in the explicit list as measured;
    # only the new optional lower buffer is instantiated by the P122 top.
    hdl = (*(swaps.get(path, path) for path in base), fresh[BUFFER], ROOT / OWNER)
    opened = (*(swaps.get(path, path) for path in inherited_opens), fresh[BUFFER])
    require(len(hdl) == len(set(hdl)) == 63 and len(includes) == 11
            and len(opened) == len(set(opened)) == EXPECTED_OPENS["generated"]
            and sorted(path.relative_to(project.out).as_posix() for path in opened) == direct["active_generated_roles"]
            and (len(project.generated), len(project.generated_ledger())) == EXPECTED_GENERATION[2:]
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, fresh[CPP])),
            "wrong exact P122 active or generated closure")
    return hdl, includes, fresh[CPP], opened, wsu, core


def rebind(original, target, name):
    fn = original[name]
    require(fn.__globals__ is original and fn.__closure__ is None and fn.__kwdefaults__ is None,
            "changed inherited verification binding")
    return FunctionType(fn.__code__, target, name, fn.__defaults__)


def model_helpers(old, p120):
    # Reuse the exact input parser (including rejection of legacy pair
    # and endpoint), and the older pinned compile/runtime validators.
    inherited = dict(old, EXPECTED_OPENS=EXPECTED_OPENS, OWNER=OWNER)
    parse_opened = rebind(old, inherited, "opened_inputs")
    parse_result = rebind(old, dict(old, TARGET=TARGET), "results")

    def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
        found, stamps = parse_opened(p105, raw, argv, pins, generated, tool_paths, rs, proof)
        require({"repository/" + name for name in (OWNER, OLD_OWNER, OLD_BUFFER)} <= found.keys()
                and sorted(label for label, _ in generated.values()) == proof["active_generated_roles"]
                and f'{old["DIR"]}/VX_{old["TARGET"]}.sv' not in found
                and f'{old["DIR"]}/{old["TOP"]}.sv' not in found,
                "missing exact snapshot/abort owner or stale mounted ancestors")
        return found, stamps

    def results(p112, mode, raw, proof):
        row = parse_result(p112, mode, raw, proof)
        paid = int(mode == "upper_b_read_media_error")
        hold = row.get("snapshot_dispose_held", -1)
        require(all(row.get(name) == paid for name in COUNTS)
                and (hold >= 8 if paid else hold == 0)
                and (not paid or all(row.get(name) == 0 for name in (
                    "bind_a", "clear_a", "clear_b", "release_a", "release_b", "group_retires"))),
                f"{mode}: missing matched disposal/ACK/held result or unauthorized healthy source action")
        return row

    local = dict(p120, TOP=TOP, MODEL=MODEL, DRIVER_ROLE=f"{DIR}/{CPP}", opened_inputs=opened_inputs)
    for name in ("diagnostics", "frontend_controls", "dependency_roles", "compile_actions", "compile_native"):
        local[name] = rebind(p120, local, name)
    return local, results


def verify(args, out, receipt, phase, old, p120, p121_direct, direct):
    receipt["bound_direct"] = direct
    p112, p106, p105 = p120["load_workflow"]()
    policies, pins, files, sources = source_inventory(old, p120, p121_direct, p112, p106, p105, direct)
    p103, _, host, stock, rs = policies
    tools, tool_paths, tool_sha = p120["configured_tools"](rs, args, p105)
    rs["CAP"] = p120["NATIVE_CAP"]
    receipt.update(source_sha256=sources, source_ledger_sha256=direct["source_ledger"],
                   source_policy_sha256=ANCESTOR_SHA, tool_sha256=tool_sha,
                   warning_policy={"count": 11, "bodies": direct["warning_blocks"]},
                   verilator_version=rs["VERILATOR_VERSION"], assertion_flags=["-DASSERTIONS", "--assert"],
                   stock_config_flags=list(stock["CONFIG_FLAGS"]),
                   configured_header_sha256=stock["CONFIGURED_HEADER_SHA256"],
                   storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                            "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                            "sample_interval_seconds": rs["POLL_SECONDS"]},
                   native_make_controls=["-j1", "OBJCACHE=", "VM_PARALLEL_BUILDS=0", "OPT_FAST=-O0", "OPT_SLOW=-O0"])
    probe, plan = probes(old, p120, p112, p106, p105, p103, out, rs, receipt, phase)
    verilator, _, _, git, python = tools
    probe.env["VERILATOR_ROOT"] = str(verilator.parent.parent / "share/verilator")
    head = p103["clean_head"](probe, git, "before")
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files",
                        "--error-unmatch", "--", *sorted(files)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(files) and set(tracked) == set(files), "untracked source role")
    index = p120["checked_index"](probe, git, files, "before")
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) ==
            rs["VERILATOR_VERSION"] + "\n", "wrong actual Verilator")

    project = host["Project"](probe, python)
    hdl, includes, cpp, active, wsu, core = prepare(old, p120, p121_direct, p112, p106, p105, project,
                                                   pins, policies, direct)
    generated = project.generated_ledger()
    ordered = p120["manifest_row"](hdl, out, pins, generated)
    include_roles = [p.relative_to(ROOT if p.is_relative_to(ROOT) else out).as_posix() for p in includes]
    require(sha("".join(f"{role}\t{stamp}\n" for role, stamp in ordered.items()).encode("ascii"))
            == direct["ordered_hdl_sha256"] and include_roles == direct["ordered_includes"],
            "different explicit HDL or include order")
    active = {p: (p.relative_to(out).as_posix(), generated[p.relative_to(out).as_posix()]) for p in active}
    lint, translate = p105["native_commands"](rs, stock, hdl, includes, cpp, TOP, False)
    receipt.update(checkout_head=head, tracked_blobs=index, generated_source_sha256=generated,
                   source_binding={"ordered_hdl": list(ordered), "ordered_hdl_sha256": direct["ordered_hdl_sha256"],
                                   "ordered_includes": include_roles, "fixture": f"{DIR}/{CPP}",
                                   "hdl_top": TOP, "cpp_standard": "c++17"},
                   rejected_warning_controls={})
    model, results = model_helpers(old, p120)
    exact_diagnostic, reject = model["diagnostics"](stock, p105, rs, wsu, core)
    for step, command, timeout in (("lint", lint, 90), ("translate", translate, 100)):
        raw = probe.step(step, (verilator, *command), timeout=timeout, stock_policy=exact_diagnostic)
        receipt["rejected_warning_controls"][step] = reject(raw)
    binary, watched, before, artifacts = model["compile_native"](
        p105, probe, receipt, tools, tool_paths, rs, cpp, translate, pins, active, direct
    )
    for mode, argv in MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "changed executable before actual test")
        raw = probe.step(label, (binary, *argv), timeout=30)
        counts = results(p112, mode, raw, direct)
        withheld = " snapshot_dispose_held=" + str(counts["snapshot_dispose_held"])
        fake = {
            "repeated_pass": raw + raw,
            "fictitious_selected_source_release": raw.replace(
                f" release_b={counts['release_b']}", f" release_b={1 - counts['release_b']}", 1),
            "fictitious_dispose_edge": raw.replace(
                f" snapshot_dispose={counts['snapshot_dispose']}", f" snapshot_dispose={1 - counts['snapshot_dispose']}", 1),
            "fictitious_snapshot_ack": raw.replace(
                f" snapshot_dispose_ack={counts['snapshot_dispose_ack']}",
                f" snapshot_dispose_ack={1 - counts['snapshot_dispose_ack']}", 1),
            "wrong_snapshot_result_hold": raw.replace(withheld, withheld + "1", 1),
        }
        require(all(value != raw for value in fake.values()), "unexercised result counterfactual")
        negative = p105["parse_controls"](lambda value: results(p112, mode, value, direct), fake)
        require(p105["digest"](binary) == before["binary"], "changed executable after actual test")
        receipt["modes"][mode] = {"argv": list(argv), "counts": counts, "binary_sha256": before["binary"],
                                  "rejected_result_controls": negative,
                                  "stdout_sha256": probe.steps[label]["log_sha256"]}
    require(tuple(receipt["modes"]) == tuple(MODES)
            and p103["clean_head"](probe, git, "after") == head
            and p120["checked_index"](probe, git, files, "after") == index, "changed checkout or mode scope")

    phase[0] = "postflight"
    project.postflight()
    count = direct["model_artifact_count"] + EXPECTED_GENERATION[3]
    members = {**artifacts, **{role: p105["canonical"](out / role) for role in generated}}
    require(len(members) == count and not artifacts.keys() & generated.keys(), "ambiguous archived model roles")
    archive, archived = p120["retained_archive"](probe, p105, members)
    require(len(archived) == count and probe.call_index == len(plan) and tuple(probe.steps) == plan
            and all(probe.steps[name]["exit_code"] == 0 for name in plan)
            and p105["stable_paths"](files) == sources and rs["fingerprints"](tool_paths) == tool_sha
            and p105["stable_paths"](watched) == before and project.generated_ledger() == generated
            and all(p105["digest"](out / row["log"]) == row["log_sha256"] for row in probe.steps.values()),
            "changed sources, tools, subprocess evidence, or retained native artifacts")
    total = sum(row["counts"]["checks"] for row in receipt["modes"].values())
    require(total == direct["native_checks"], "different actual mounted check total")
    receipt.update(assertions_enabled=True, native_checks=total, binary_sha256=before["binary"],
                   native_archive=archive.name, native_archive_sha256=p105["digest"](archive),
                   archived_objects_and_generated_sources=archived)
    probe.sample()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    phase, out = ["preflight"], None
    receipt = {"schema_version": 1, "target": "wave16-dxa-stock-snapshot-disposal",
               "scope": "Optional modeled snapshot authority disposal; no scope or lender release, peer mutation or erase.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False}
    try:
        old, p120, p121_direct = old_workflow()
        direct = measured_seal(p120)
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "requires a canonical out-of-checkout path")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "requires a fresh empty output directory")
        out = target
        verify(args, out, receipt, phase, old, p120, p121_direct, direct)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            tarfile.TarError) as exc:
        receipt["failure"] = {"phase": phase[0], "reason": str(exc), "code": getattr(exc, "code", "unqualified")}
        print(f"P122 stock snapshot disposal [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P122 stock snapshot disposal {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
