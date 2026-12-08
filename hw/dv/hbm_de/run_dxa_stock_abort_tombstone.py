#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh optional modeled stock-DXA failed-execution tombstone qualification."""

import argparse
import json
import re
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path
from types import FunctionType
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[3]
DV = "hw/dv/hbm_de"
RTL = "hw/rtl/dxa/v2"
SCRIPTS = "hw/scripts"
RUNNER = f"{DV}/run_dxa_stock_abort_tombstone.py"
ANCESTOR = f"{DV}/run_dxa_stock_failure_discard.py"
ANCESTOR_SHA = "4745a551717d906d7d26aac9e2e25ae3a6a6b93b4539328fb8e5cff604ce003c"
ANCESTOR_GIT = "eb91cf9df17690a327cf3f10ecb23b6e21595df7"
PARENT = "81098c72df97218f77bb808b9aa7d0be116e6e57"
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p121"
CPP = "tb_stock_abort_tombstone.cpp"
CPP_GENERATOR = f"{DV}/derive_p121_stock_abort_cpp.py"
OWNER = f"{RTL}/VX_dxa_stock_abort_retire_owner.sv"
ENDPOINT = f"{RTL}/VX_dxa_v2_rv64_guarded_role_txbar_endpoint.sv"
PAIR = f"{RTL}/VX_dxa_v2_rv64_guarded_role_pair_service.sv"
P120_TILE = "VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard.sv"
PROJECT_ROLE = ("endpoint", "pair", "tile", "top", "board", "cpp")
PROJECT_ROLE_SV = PROJECT_ROLE[:-1]
PROJECT_STEPS = tuple("derive-p121-" + key for key in PROJECT_ROLE)
PINNED_DEPS = ("driver", "unity", "verilated", "verilated_threads")
MODES = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
}
EXPECTED_OPENS = {"git": 178, "generated": 16, "tool": 3}
EXPECTED_GENERATION = (44, 72, 45, 78)
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")

# Reference only. Fresh configured evidence is produced independently below.
DIRECT = json.loads(r'''{
  "source": "875380ff9073594a274186e42edd5b7f3c97548c",
  "tree": "7b3ccce69d2d096d6d2b5206bac0d8cf034a0b48",
  "parent": "81098c72df97218f77bb808b9aa7d0be116e6e57",
  "source_mapping": "The measured corrected R4 native build used exact private paths; the direct source candidate binds the byte-identical seven mounted roles and a separate isolated fixture, not a checkout of that tree. This named gate regenerates every ancestor.",
  "modes": {
    "mounted": {
      "argv": [],
      "checks": 187877,
      "cycles": 3119,
      "exit_code": 0,
      "stdout_sha256": "7ccf49fa6a1d22c1aea97bce797583b9aa65287f85e1571924d06f13d9e12622"
    },
    "upper_b_audit_mismatch": {
      "argv": [
        "--upper-b-audit-mismatch"
      ],
      "checks": 110309,
      "cycles": 1886,
      "exit_code": 0,
      "stdout_sha256": "63a34253177938f6a31b943e45c51ef3955dc53deef21ac2756f85080888431d"
    },
    "upper_b_read_media_error": {
      "argv": [
        "--upper-b-read-media-error"
      ],
      "checks": 91945,
      "cycles": 1570,
      "exit_code": 0,
      "stdout_sha256": "e849c5571cdae032b6ad0ec653f5907bab929df2e222ca4f456f136b62564738"
    },
    "wrong_first": {
      "argv": [
        "--wrong-first"
      ],
      "checks": 3667,
      "cycles": 64,
      "exit_code": 0,
      "stdout_sha256": "acd32badec83a08d7366078131dce145c75a06012f83cde96e1369a1a6b541f5"
    }
  },
  "native_checks": 393798,
  "assets": {
    "hw/scripts/derive_p121_stock_abort_endpoint.py": [
      "c28f7fc50288a6b41afd617bb9d6aec38c10834d",
      "0b1ee3e2d3a5b1432ecbd6cf56f7ac60e443eb9af44b395db0f815e6a2d4486a"
    ],
    "hw/scripts/derive_p121_stock_abort_pair.py": [
      "128f04588092aa820b006b32a61e469672b15387",
      "b9ff11b19316b3265e10be9d90d61cb756e6adc54743316eda05016d0f133dd1"
    ],
    "hw/scripts/derive_p121_stock_abort_tile.py": [
      "e3a155c9fc418ba5b8aa47086b65cf607afcc422",
      "063e14dceca17ebcf3df4866aa080f7bc85958893d634a635b333495d4630f47"
    ],
    "hw/scripts/derive_p121_stock_abort_top.py": [
      "1255b2b5f615fb88e2761a850c623808e6b30f6a",
      "4c916967cad83916366e70d3207b14e52037052f35cdbe7e0ef7337c725889c8"
    ],
    "hw/scripts/derive_p121_stock_abort_board.py": [
      "5e3c7ba024269e50293ecda0bc9be9b8bdb1d40b",
      "dfa54e25cd5d6f528f8e6621b737e74bc74998a721ff6b2db2f31d0e274c5201"
    ],
    "hw/dv/hbm_de/derive_p121_stock_abort_cpp.py": [
      "bd12d9ee119582f08bd369c90145836e54524149",
      "673af005564079deecf1016199f70c96b218c0cbf370966e9e913f4e0468c4cd"
    ],
    "hw/rtl/dxa/v2/VX_dxa_stock_abort_retire_owner.sv": [
      "d215368a4342088b792c3f5d881969c7f4e82815",
      "620040e0d747f106ff41aaca82b5c3dc04ef69f80f45dbecc5806f659ba81889"
    ]
  },
  "recipe": {
    "endpoint": {
      "file": "VX_dxa_v2_rv64_guarded_role_txbar_endpoint_abort_tombstone.sv",
      "stdout": {
        "input": "59101d7b0acbaf913480d657ed7aac7f554d1834a5d440052ec92aedb7d8b71b",
        "output": "5b7e28eb858327f75461cccc548b494f999d7a53a1686010de23fc27bb2cca24",
        "edits": 8,
        "inverse_verified": true
      },
      "stdout_sha256": "273b3b5f9022f535ed12879326f5e09d81bb6b54650bb6c82b4f51f377b00829"
    },
    "pair": {
      "file": "VX_dxa_v2_rv64_guarded_role_pair_service_abort_tombstone.sv",
      "stdout": {
        "input": "3acc071a940e7bad36867882b358870dccbd44510dbe17af71c7d0dac5acbaef",
        "output": "2ff958a7dd6aea6cdd1415795354c76056b694be99b5571d09fef3e9c90a628d",
        "edits": 10,
        "inverse_verified": true
      },
      "stdout_sha256": "22822218556afff65c26eb4d6636cb35a83960d8b396866025f61802bf9bd7f8"
    },
    "tile": {
      "file": "VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard_abort_tombstone.sv",
      "stdout": {
        "input": "e29bc565a36b8fc255bffbaf03aedc6feae2719c8a3935fd6c33070a014fa10a",
        "output": "09d1286977c80ca03c63c848957b25720e3656eabab8272c08633f32c4e43749",
        "edits": 6,
        "inverse_verified": true
      },
      "stdout_sha256": "627bb0b660f3de818c590153b08264e86ccedd9aaed025a8e7f22099672a2b31"
    },
    "top": {
      "file": "VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone.sv",
      "stdout": {
        "input": "eab57a66a77ce9ff5c328678b760da2b3f8550cf9e6641d9d5806e82c9f388eb",
        "output": "3b2d88ab1a2197f3c0e1b23a153dd36fe05fb790183d4b4ecaacb3a379192dc3",
        "edits": 6,
        "inverse_verified": true
      },
      "stdout_sha256": "8860cf3671d19935aca7b6963d1cc970e3a9e1ba236744731a71417c463c62da"
    },
    "board": {
      "file": "tb_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_top.sv",
      "stdout": {
        "input": "833a778bfe4b73aa1814a70df709bcb5f230e2fb0f479310da3b5c2910768ff5",
        "output": "07f1657ae281b67abf1e4c49f2ca800efdae24b33ea6f97e7ef72a6e621e3b84",
        "edits": 7,
        "inverse_verified": true
      },
      "stdout_sha256": "dc2af387f6097bb690aa20d1e317d456c808394e992c188424328b97ff0dd171"
    },
    "cpp": {
      "file": "tb_stock_abort_tombstone.cpp",
      "input": "e711dff02bc51899ef14a1cf5c19f570b2c4b0091723096d69935b502ec7191d",
      "output": "caa60c5dd5ab5875a2170b4aa0d8d568fd408ec11955197ffc2744bb7cb28a96",
      "stdout_sha256": "c5d783232cb54e32826e73629d9548a7788b00b824a8f52ab9b9080943fa2ff2"
    }
  },
  "source_ledger": "be97a274d01476e8d1fa52e730b4174615a22e4261a6c7d76de48999d0e896a0",
  "ordered_hdl_sha256": "d7041476263fcee2811dee905a6ddce09d4df61ed2c7330a2d12b832ca9302de",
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
  "explicit_hdl": 61,
  "opened_count": 197,
  "role_counts": {
    "git": 178,
    "generated": 16,
    "tool": 3
  },
  "opened_ledger": "61c3e4b109ceeade9ab59ed7209de4656872ad083ac7d313f0b3512fe475937f",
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
  "header_sha256": "033c6825661a9054dffbe09973ff99beebf420efc855c33ae896fac57ba77e0a",
  "model_inventory_sha256": "d09fc240aa7e62c6b2a5d5749eb52b9c9cffc94d4ab3a63fc166921586cf07dc",
  "model_artifact_count": 104,
  "binary_sha256": "db67c947a60333e1d4c12f27d73267217c15d8aab58b579b1bc91c8ff72d129f",
  "actual_verfiles_sha256": "ab75182b714066fe2f995137408f94b5546be9e43d439fc35123b641bac96e32",
  "direct_archive_sha256": "7a6997011bcf3616a46ea8e951785a6de1dfd919ab89d8349c70b67de2a471bf",
  "direct_archive_member_count": 119,
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "direct_exit_ledger_sha256": "e61d77be60921fa400300e00eafe394a44e1e3b2c8956c3325367a530c6cfe32",
  "direct_archive_members_sha256": "2b78eebf7a03b0db954d50910f7b0c0fe65a0df25aae8fc4adf831ac0f0869b0",
  "direct_archive_manifest_sha256": "99351cb84a82c00049039145fc43241a2f5e1cd0409e0513f883b446525e4703",
  "min_sampled_free_bytes": 11097251840,
  "max_sampled_logical_bytes": 126963880,
  "compile_log_sha256": "5c39a38bf0581d09125a78ca92c866baca9fc631af502c6034bff065593a3b5c",
  "normalized_deps": {
    "driver": "6ea1f9b527017406cbe706e5939e6378fddeb2fad0265ba5dd127a525814dfe8",
    "unity": "ae727630ea39839be4f39ce22d1e7162b2d7ddcc066db91c1224655e76209fcd",
    "verilated": "dde37fc45e4baacc62b83d3ebda8d6657f2e85d5a06fd9479e8250fd701b4fd5",
    "verilated_threads": "31b08dbfcc3a7b02bbc27f98458de1f3b3e00d21f52fbc6a5e9534cee836d039"
  },
  "direct_deps": {
    "driver": "dd4539b94f3bfce0c20c173824bd63421a19826c5ea0f693a82174a2b4a0d3df",
    "unity": "cddffa98d39d7d35e59b3e900bea4db054d8c146ef21c3a72340cdba8619adc4",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "dep_count": {
    "driver": 7,
    "unity": 95,
    "verilated": 12,
    "verilated_threads": 7
  }
}''')


class Projection(NamedTuple):
    generator: str
    source: Path
    filename: str


class GateError(RuntimeError):
    """A frozen input or current result does not qualify this mounted gate."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    from hashlib import sha256
    return sha256(body).hexdigest()


def generator(key):
    return CPP_GENERATOR if key == "cpp" else f"{SCRIPTS}/derive_p121_stock_abort_{key}.py"


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P120 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published P120 policy changed")
    scope = {"__file__": str(path), "__name__": "_p121_private_p120_workflow"}
    exec(compile(body, str(path), "exec", dont_inherit=True), scope)
    require(scope["ROOT"] == ROOT and scope["RUNNER"] == ANCESTOR
            and scope["git_blob"](path) == ANCESTOR_GIT and scope["MODES"] == MODES,
            "different qualified P120 policy or mode contract")
    return scope


def measured_seal(old):
    d = DIRECT
    require(isinstance(d, dict), "final fresh P121 mounted reference is not sealed")
    sha_keys = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256",
                "model_inventory_sha256", "binary_sha256", "actual_verfiles_sha256",
                "direct_archive_sha256", "direct_exit_ledger_sha256", "direct_archive_members_sha256",
                "direct_archive_manifest_sha256", "compile_log_sha256", "strict_driver_log_sha256")
    require(all(HEX.fullmatch(d.get(key, "")) for key in sha_keys)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["explicit_hdl"] == 61 and d["opened_count"] == 197
            and d["role_counts"] == EXPECTED_OPENS and d["warning_blocks"] == list(old["WARNING_BLOCKS"])
            and d["min_sampled_free_bytes"] >= old["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= old["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"],
            "final mounted reference does not bind the qualified disk/input/diagnostic envelope")
    require(set(d["assets"]) == {OWNER, *(generator(key) for key in PROJECT_ROLE)}
            and all(len(stamps) == 2 and OID.fullmatch(stamps[0]) and HEX.fullmatch(stamps[1])
                    for stamps in d["assets"].values())
            and set(d["recipe"]) == set(PROJECT_ROLE)
            and all(d[k].keys() == set(PINNED_DEPS) for k in ("dep_count", "direct_deps", "normalized_deps"))
            and all(HEX.fullmatch(stamp) for k in ("direct_deps", "normalized_deps") for stamp in d[k].values()),
            "unsealed mounted source or exact compiler prerequisites")
    require(tuple(d["modes"]) == tuple(MODES)
            and all(entry["argv"] == list(MODES[key]) and entry["exit_code"] == 0
                    and entry["checks"] > 0 and entry["cycles"] > 0 and HEX.fullmatch(entry["stdout_sha256"])
                    for key, entry in d["modes"].items())
            and sum(entry["checks"] for entry in d["modes"].values()) == d["native_checks"],
            "unsealed or incomplete original mounted mode receipts")
    return d


def source_inventory(old, p112, p106, p105, direct):
    policies, _, old_files, old_seen = old["source_inventory"](p112, p106, p105, old["sealed"]())
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 258 and RUNNER not in old_seen and old_seen.keys().isdisjoint(additions),
            "changed or aliased authored input scope")
    pins = old_seen | {name: stamps[1] for name, stamps in additions.items()}
    files = old_files | {name: p105["canonical"](ROOT / name) for name in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 265 and len(seen) == len(files) == 266
            and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(old["git_blob"](files[name]) == stamps[0] for name, stamps in additions.items())
            and p105["ledger"](pins) == direct["source_ledger"], "exact new or inherited source bytes changed")
    return policies, pins, files, seen


def probes(old, p112, p106, p105, p103, out, rs, receipt, phase):
    probe, inherited = old["child_probe"](p112, p106, p105, p103, out, rs, receipt, phase)
    split = inherited.index("lint")
    require(len(inherited) == 80 and split == 68
            and inherited[split:split + 4] == ("lint", "translate", "strict-driver", "compile")
            and inherited[split - 3:split] == old["PROJECT_STEPS"]
            and inherited[-4:] == ("git-root-after", "git-head-after", "git-status-after", "git-index-after"),
            "changed inherited subprocess boundary")
    plan = (*inherited[:split], *PROJECT_STEPS, *inherited[split:])
    require(len(plan) == len(set(plan)) == 86, "ambiguous new mounted command plan")
    probe.plan = plan
    return probe, plan


def prepare(old, p112, p106, p105, project, pins, policies, direct):
    base, includes, old_cpp, inherited_opens, wsu, core = old["prepare"](
        p112, p106, p105, project, pins, policies, old["sealed"]()
    )
    require(len(base) == len(set(base)) == 59 and len(inherited_opens) == 14
            and (len(project.generated), len(project.generated_ledger())) == EXPECTED_GENERATION[:2],
            "wrong fresh published P120 preparation scope")
    base_path = project.out / old["ROUTE_ROLE"]
    old_top = base_path / ("VX_" + old["TARGET"] + ".sv")
    old_tile = base_path / P120_TILE
    old_board = base_path / (old["TOP"] + ".sv")
    sources = dict(endpoint=ROOT / ENDPOINT, pair=ROOT / PAIR, tile=old_tile,
                   top=old_top, board=old_board, cpp=old_cpp)
    projected = {
        key: Projection(generator(key), source,
                        TOP + ".sv" if key == "board" else CPP if key == "cpp" else
                        source.stem + "_abort_tombstone.sv")
        for key, source in sources.items()
    }
    outdir = project.out / DIR
    outdir.mkdir()
    expected = {}
    for key, step in zip(PROJECT_ROLE, PROJECT_STEPS):
        spec, bound = projected[key], direct["recipe"][key]
        require(spec.filename == bound["file"], "wrong projected output identity")
        source = p105["canonical"](spec.source)
        if key == "cpp":
            input_sha, output_sha = bound["input"], bound["output"]
        else:
            record = bound["stdout"]
            input_sha, output_sha = record["input"], record["output"]
            require(type(record["edits"]) is int and record["edits"] > 0 and record["inverse_verified"] is True,
                    "unbound inverse shape")
        require(p105["digest"](source) == input_sha and HEX.fullmatch(output_sha), "unbound projection input")
        raw = project.probe.step(step, (project.python, "-B", ROOT / spec.generator, source,
                                       outdir / spec.filename), timeout=35, exact_stdout=bound["stdout_sha256"])
        if key == "cpp":
            require(raw == output_sha + "\n", "changed exact P121 C++ projection receipt")
        else:
            require(json.loads(raw) == bound["stdout"], "changed exact inverse P121 projection receipt")
        expected[spec.filename] = output_sha
    outputs = project.remember(outdir, expected)
    fresh = {key: outputs[item.filename] for key, item in projected.items()}
    swaps = {sources[key]: fresh[key] for key in ("pair", "tile", "top", "board")}
    require(len(swaps) == 4 and swaps.keys() <= set(base)
            and sources["endpoint"] not in base, "unbound old physical source replacements")
    hdl = (*(swaps.get(path, path) for path in base), fresh["endpoint"], ROOT / OWNER)
    generated = (*(swaps.get(path, path) for path in inherited_opens), fresh["endpoint"], fresh["pair"])
    require(len(hdl) == len(set(hdl)) == 61 and len(includes) == 11
            and len(generated) == len(set(generated)) == EXPECTED_OPENS["generated"]
            and (len(project.generated), len(project.generated_ledger())) == EXPECTED_GENERATION[2:]
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, fresh["cpp"])),
            "wrong exact P121 active or generated closure")
    return hdl, includes, fresh["cpp"], generated, wsu, core


def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
    lines = raw.splitlines()
    require([row for row in lines if re.match(r"^C\b", row)] == ['C "' + " ".join(map(str, argv)) + '"'],
            "different actual frontend command")
    tools = {tool_paths["verilator/" + name].resolve(strict=True): ("verilator/" + name, stamp)
             for name, stamp in rs["VERILATOR_OPENED"].items()}
    require(len(generated) == EXPECTED_OPENS["generated"] and generated.keys().isdisjoint(tools),
            "aliased or missing active generated input")
    found, stamps, counts = {}, {}, dict.fromkeys(EXPECTED_OPENS, 0)
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S"
                and all(x.isascii() and x.isdecimal() for x in row[1:7]), "malformed actual open")
        path = Path(row[-1])
        require(str(path) == row[-1], "noncanonical observed source")
        if path.is_relative_to(ROOT):
            rel = path.relative_to(ROOT).as_posix()
            require(rel in pins and path.suffix in (".sv", ".vh"), "unbound tracked open")
            role, stamp, kind = "repository/" + rel, pins[rel], "git"
        elif path in generated:
            (role, stamp), kind = generated[path], "generated"
        else:
            require(path in tools, "unbound tool open")
            (role, stamp), kind = tools[path], "tool"
        require(role not in found and p105["canonical"](path).stat().st_size == int(row[1])
                and p105["digest"](path) == stamp, "duplicate or changed actually opened source")
        found[role], stamps[role] = path, stamp
        counts[kind] += 1
    require(len(found) == proof["opened_count"] and counts == proof["role_counts"]
            and {role for role, _ in generated.values()} <= found.keys()
            and "repository/" + ENDPOINT not in found and "repository/" + PAIR not in found
            and "repository/" + OWNER in found
            and p105["ledger"](stamps) == proof["opened_ledger"], "wrong exact physical HDL open closure")
    return found, stamps


def bound_model_helpers(old):
    # P120 fingerprints/validation bodies remain exact; bind the new model,
    # driver and wider active source set in a separate per-run namespace.
    local = dict(old, TOP=TOP, MODEL=MODEL, DRIVER_ROLE=f"{DIR}/{CPP}", opened_inputs=opened_inputs)
    for name in ("diagnostics", "frontend_controls", "dependency_roles", "compile_actions", "compile_native"):
        fn = old[name]
        require(fn.__globals__ is old and fn.__closure__ is None and fn.__kwdefaults__ is None,
                "changed inherited verification helper binding")
        local[name] = FunctionType(fn.__code__, local, name, fn.__defaults__)
    return local


def results(p112, mode, raw, direct):
    prefix = f"PASS {TARGET}_{mode} "
    require(raw.startswith(prefix) and raw.endswith("\n") and len(raw.splitlines()) == 1,
            f"{mode}: malformed mounted result")
    row = {}
    for field in raw[len(prefix):-1].split(" "):
        match = COUNTER.fullmatch(field)
        require(match is not None and match[1] not in row, f"{mode}: malformed or duplicate native counter")
        row[match[1]] = int(match[2])
    p112["prove_distinct_boundaries"](mode, row)
    paid = int(mode == "upper_b_read_media_error")
    actual_edges = ("cancel0", "cancel2", "cancel_w0", "cancel_w2",
                    "abort_books", "abort_commits", "abort_acks", "abort_results")
    holds = ("cancel_hold0", "cancel_hold2", "abort_held")
    require(all(row.get(key) == paid for key in actual_edges)
            and all(row.get(key, -1) >= (8 if paid else 0) and (paid or row[key] == 0) for key in holds)
            and (not paid or all(row.get(key) == 0 for key in (
                "bind_a", "clear_a", "clear_b", "stock_waits", "stock_txbar", "stock_wakes",
                "group_retires", "release_a", "release_b"))),
            f"{mode}: mixed tombstone, retained source, or original failure scope")
    expected = direct["modes"][mode]
    require((row["checks"], row["cycles"]) == (expected["checks"], expected["cycles"])
            and sha(raw.encode("utf-8")) == expected["stdout_sha256"], f"{mode}: exact raw receipt changed")
    return row


def verify(args, out, receipt, phase, old, direct):
    receipt["bound_direct"] = direct
    p112, p106, p105 = old["load_workflow"]()
    policies, pins, files, sources = source_inventory(old, p112, p106, p105, direct)
    p103, _, host, stock, rs = policies
    tools, tool_paths, tool_sha = old["configured_tools"](rs, args, p105)
    rs["CAP"] = old["NATIVE_CAP"]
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
    probe, plan = probes(old, p112, p106, p105, p103, out, rs, receipt, phase)
    verilator, _, _, git, python = tools
    probe.env["VERILATOR_ROOT"] = str(verilator.parent.parent / "share/verilator")
    head = p103["clean_head"](probe, git, "before")
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files",
                        "--error-unmatch", "--", *sorted(files)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(files) and set(tracked) == set(files), "untracked source role")
    index = old["checked_index"](probe, git, files, "before")
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) ==
            rs["VERILATOR_VERSION"] + "\n", "wrong actual Verilator")
    project = host["Project"](probe, python)
    hdl, includes, cpp, active, wsu, core = prepare(old, p112, p106, p105, project, pins, policies, direct)
    generated = project.generated_ledger()
    ordered = old["manifest_row"](hdl, out, pins, generated)
    include_roles = [p.relative_to(ROOT if p.is_relative_to(ROOT) else out).as_posix() for p in includes]
    require(sha("".join(f"{role}\t{stamp}\n" for role, stamp in ordered.items()).encode())
            == direct["ordered_hdl_sha256"] and include_roles == direct["ordered_includes"],
            "different explicit HDL or include order")
    active = {p: (p.relative_to(out).as_posix(), generated[p.relative_to(out).as_posix()]) for p in active}
    lint, translate = p105["native_commands"](rs, stock, hdl, includes, cpp, TOP, False)
    receipt.update(checkout_head=head, tracked_blobs=index, generated_source_sha256=generated,
                   source_binding={"ordered_hdl": list(ordered), "ordered_includes": include_roles,
                                   "fixture": f"{DIR}/{CPP}", "hdl_top": TOP, "cpp_standard": "c++17"},
                   rejected_warning_controls={})
    model = bound_model_helpers(old)
    exact_diagnostic, reject = model["diagnostics"](stock, p105, rs, wsu, core)
    for step, command, timeout in (("lint", lint, 90), ("translate", translate, 100)):
        text = probe.step(step, (verilator, *command), timeout=timeout, stock_policy=exact_diagnostic)
        receipt["rejected_warning_controls"][step] = reject(text)
    binary, watched, before, artifacts = model["compile_native"](
        p105, probe, receipt, tools, tool_paths, rs, cpp, translate, pins, active, direct
    )
    for mode, argv in MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "changed executable before actual test")
        raw = probe.step(label, (binary, *argv), timeout=30)
        counts = results(p112, mode, raw, direct)
        negative = p105["parse_controls"](lambda value: results(p112, mode, value, direct), {
            "repeated_pass": raw + raw,
            "fictitious_common_abort": raw.replace(f" abort_commits={counts['abort_commits']}",
                                                   f" abort_commits={1 - counts['abort_commits']}", 1),
            "fictitious_selected_source_release": raw.replace(f" release_b={counts['release_b']}",
                                                              f" release_b={1 - counts['release_b']}", 1),
        })
        require(p105["digest"](binary) == before["binary"], "changed executable after actual test")
        receipt["modes"][mode] = {"argv": list(argv), "counts": counts, "binary_sha256": before["binary"],
                                   "rejected_result_controls": negative,
                                   "stdout_sha256": probe.steps[label]["log_sha256"]}
    require(tuple(receipt["modes"]) == tuple(MODES)
            and p103["clean_head"](probe, git, "after") == head
            and old["checked_index"](probe, git, files, "after") == index, "changed checkout or mode scope")

    phase[0] = "postflight"
    project.postflight()
    cap = direct["model_artifact_count"] + EXPECTED_GENERATION[3]
    members = {**artifacts, **{role: p105["canonical"](out / role) for role in generated}}
    require(len(members) == cap and not artifacts.keys() & generated.keys(), "ambiguous archived model roles")
    archive, archived = old["retained_archive"](probe, p105, members)
    require(len(archived) == cap and probe.call_index == len(plan) and tuple(probe.steps) == plan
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
    receipt = {"schema_version": 1, "target": "wave16-dxa-stock-abort-tombstone",
               "scope": "Optional modeled failed-execution tombstone; no stock success, lease or source reopen.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False}
    try:
        # A provisional source must fail before creating a configured evidence directory.
        old = old_workflow()
        direct = measured_seal(old)
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "requires a canonical out-of-checkout path")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "requires a fresh empty output directory")
        out = target
        verify(args, out, receipt, phase, old, direct)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            tarfile.TarError) as exc:
        receipt["failure"] = {"phase": phase[0], "reason": str(exc), "code": getattr(exc, "code", "unqualified")}
        print(f"P121 stock abort tombstone [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P121 stock abort tombstone {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
