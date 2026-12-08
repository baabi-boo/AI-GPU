#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh optional failed-source audit eligibility revocation qualification."""

import argparse
import json
import re
import subprocess
import sys
import tarfile
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DV = "hw/dv/hbm_de"
RTL = "hw/rtl/dxa/v2"
RUNNER = f"{DV}/run_dxa_stock_failed_source_audit_revoke.py"
ANCESTOR = f"{DV}/run_dxa_stock_snapshot_disposal.py"
ANCESTOR_SHA = "52cb0ce3360b34b64900059159e69f947aaad1f423529c347b7afb8a5f7e1d32"
ANCESTOR_GIT = "ca8394990f96b236c27bce5e37457fecdd3ba290"
PARENT = "2c38befa7f90ef7831ed470fba4bdd101fb833a6"
TARGET = "dxa_stock_failed_source_audit_revoke"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p123"
CPP = "tb_stock_failed_audit_revoke.cpp"
OWNER = f"{RTL}/VX_dxa_failed_source_audit_revoke_owner.sv"
OLD_AUDITOR = f"{RTL}/VX_dxa_v2_guarded_resident_upload_verify.sv"
AUDITOR = "VX_dxa_v2_guarded_resident_upload_verify_failed_revoke.sv"
GENERATORS = {
    "auditor": "hw/scripts/derive_p123_failed_source_auditor.py",
    "top": "hw/scripts/derive_p123_stock_audit_revoke_top.py",
    "dv": f"{DV}/derive_p123_mounted_dv.py",
}
STEPS = tuple("derive-p123-" + name for name in GENERATORS)
MODES = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
}
REVOKE_COUNTS = ("audit_revoke_writes", "audit_revoke_acks", "audit_revoke_results")
PROJECTION = {"auditor": AUDITOR, "top": "VX_" + TARGET + ".sv", "board": TOP + ".sv", "cpp": CPP}
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Populate only from the bounded direct run on canonical exact assets.
# The named gate never reads or substitutes the archive or executable.
DIRECT = json.loads(r'''{
  "source": "0ca973b9863c440ae4903968e2274d584dfb5eb1",
  "tree": "734a7834430210a1076635a5254e0f5da11d11a1",
  "parent": "2c38befa7f90ef7831ed470fba4bdd101fb833a6",
  "source_mapping": "Exact direct model used measured private paths; the named gate regenerates the same tracked assets and ancestry.",
  "assets": {
    "hw/scripts/derive_p123_failed_source_auditor.py": [
      "ef95e512f655016a757df575d14ea41990bb12ae",
      "10ce073ef3c928cefb3e94a9280c87dee621dd3347d8f85964024ce24874b24a"
    ],
    "hw/scripts/derive_p123_stock_audit_revoke_top.py": [
      "3e2a8cf5f0ff3a934f670a97604ffa9bd4575d72",
      "52410b45c1cd69e3ac744c1053b1f710f29172cf6b52e2a203110f120dd84a38"
    ],
    "hw/dv/hbm_de/derive_p123_mounted_dv.py": [
      "ea01dad9cba21763da0a8f9d2af08b594f63be4c",
      "4a5fc62bf386d309c52f6b4d1636285f572350a3b5cc79d92a2100f87a959ded"
    ],
    "hw/rtl/dxa/v2/VX_dxa_failed_source_audit_revoke_owner.sv": [
      "36c0fefa5f1492741a8b34ce8299beee82269563",
      "362547da4f86b0e4aa20bd38f42554c8292d6508cd5c51831a76b05f472c090a"
    ]
  },
  "source_ledger": "3a3dd6826e65d423ee5717ac45fb424adac03ea0913b42985c472d10b9dc7d85",
  "ordered_hdl_sha256": "e1e6d26c1cdbbd243783bdb8afe1cd8e561e35904b48efb8b8c960a28f5bd630",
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
  "explicit_hdl": 64,
  "opened_count": 200,
  "role_counts": {
    "tool": 3,
    "git": 179,
    "generated": 18
  },
  "opened_ledger": "524350121b19cff7384cfda6a88ebcf57af597aa9b1c2825b4db3135f6f4ac4f",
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
    "p123/VX_dxa_stock_failed_source_audit_revoke.sv",
    "p123/VX_dxa_v2_guarded_resident_upload_verify_failed_revoke.sv",
    "p123/tb_dxa_stock_failed_source_audit_revoke_top.sv",
    "p91-prod/VX_hbm3e_banked_guarded_rs_span_service.sv",
    "p94-prod/VX_hbm3e_axi_u64_guarded_addr26.sv"
  ],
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
  "header_sha256": "64383cc150be5512a46cbb8d218780c57aefc0e35c52233d646927089f2db711",
  "binary_sha256": "75e433b788890a9a22bda49724df3ae9940570de2f9f0aea0dc81c9cfbb866ca",
  "actual_verfiles_sha256": "b15b2d94a9af7116f5441bc9506d807e2df45a39f8d1b0fe2c35d5c38474fb68",
  "direct_archive_sha256": "ea0a9a2faa88ab80ad94f02eb7efa2776e9c16f82084c38e33a38c240c6b35c3",
  "direct_archive_member_count": 121,
  "direct_archive_members_sha256": "f82a44a2b272e48046e7daca6e9c115775467dc8dfd820a196d70e6068376e26",
  "direct_archive_manifest_sha256": "61ad91f21f03dba39eb32e99eae8576d11d96e2bdfb1a87d693af35841d8ec3a",
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "compile_log_sha256": "7c110868929b5fcb7a8ddf26db7bbe3382de698a1bbe1572426ca785a8b35ae7",
  "model_artifact_count": 104,
  "model_inventory_sha256": "9c5f44a33c666fae3c34ce03964908d59dfc38888ff9f51601bffd01a5ce009a",
  "min_sampled_free_bytes": 11110342656,
  "max_sampled_logical_bytes": 110316778,
  "direct_deps": {
    "driver": "12defe2d82641e2f4c4a4e722f322d0e2789ca84471791ded9ad9439dedf3f05",
    "unity": "e96c5abcc5a1a223d3f68d99c81f2074aef02592fd6a7f22b2f1dd449f92ed91",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "normalized_deps": {
    "driver": "688741d1e2a3c63e8266dd18c4d7e88c39268068b7cfe016376ab39daca38b79",
    "unity": "09031421ac97032bb452d5dc8a0252f7e530ae885633a213ef4683b1bff74442",
    "verilated": "dde37fc45e4baacc62b83d3ebda8d6657f2e85d5a06fd9479e8250fd701b4fd5",
    "verilated_threads": "31b08dbfcc3a7b02bbc27f98458de1f3b3e00d21f52fbc6a5e9534cee836d039"
  },
  "dep_count": {
    "driver": 7,
    "unity": 95,
    "verilated": 12,
    "verilated_threads": 7
  },
  "recipe": {
    "auditor": {
      "file": "VX_dxa_v2_guarded_resident_upload_verify_failed_revoke.sv",
      "stdout": {
        "edits": 6,
        "input": "a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92",
        "inverse": true,
        "output": "9f8b6d15c74a0c0b37bcfd07db37d8d34dddb594d7498aec7ad70331b28e23ce"
      },
      "stdout_sha256": "2eace568e0032b6c9d6473e648da1a90e99f0c25b760c40e7dc8fc551eedf6b9"
    },
    "top": {
      "file": "VX_dxa_stock_failed_source_audit_revoke.sv",
      "stdout": {
        "edits": 4,
        "input": "3d641b799658f2252c1294e1b0a579c9456c1026c2c64c532cee9cef529203ac",
        "inverse": true,
        "output": "b44bb29ce5e8c641773af1c40ad57b1e82eff5a0ac4990686898d2b2b986f897"
      },
      "stdout_sha256": "c0098c36f905ba91333bdf21ecfae9c46a19b877c4b5140e8a2ba664a727df10"
    },
    "dv": {
      "input": {
        "tb_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_abort_tombstone_snapshot_disposal_top.sv": "14c0f75c252f83b2e8d14b373f9177196b586fd5f326e150f2fec51e480a8dd4",
        "tb_stock_snapshot_disposal.cpp": "65af06c8f2a525755468a1e55d184404655e7a227f9342d78634e73698bb2415"
      },
      "files": {
        "tb_dxa_stock_failed_source_audit_revoke_top.sv": "000fbd47a633ffcdecdf968bcc4e4a7350f85c4ab6db2bc2255c0095bbe58b7f",
        "tb_stock_failed_audit_revoke.cpp": "93d50e658804e7b156bc8cf8bb2a87ae3dc4f3a390b80e6f7d8bc897af8ac6a7"
      },
      "edits": {
        "tb_dxa_stock_failed_source_audit_revoke_top.sv": 4,
        "tb_stock_failed_audit_revoke.cpp": 21
      },
      "stdout_sha256": "b2fea8ddda21cca8d37ddb250df050842445e75f1f26f7c3cc008441d79d6b66"
    }
  },
  "modes": {
    "mounted": {
      "argv": [],
      "checks": 194103,
      "cycles": 3119,
      "exit_code": 0,
      "stdout_sha256": "fdd570f956082c43eab4a1d3984b6bc294c0582ca5c9df5d6222237dd25e8a2b"
    },
    "upper_b_audit_mismatch": {
      "argv": [
        "--upper-b-audit-mismatch"
      ],
      "checks": 114069,
      "cycles": 1886,
      "exit_code": 0,
      "stdout_sha256": "b44ba7d3be20f07d7ab5c991d84cb2021f81427c38532ca2a694791b1f33d54e"
    },
    "upper_b_read_media_error": {
      "argv": [
        "--upper-b-read-media-error"
      ],
      "checks": 97040,
      "cycles": 1596,
      "exit_code": 0,
      "stdout_sha256": "94007fe7791b1549ec258041995159ee1f286c6574ac6a2073f5788958143ef5"
    },
    "wrong_first": {
      "argv": [
        "--wrong-first"
      ],
      "checks": 3783,
      "cycles": 64,
      "exit_code": 0,
      "stdout_sha256": "8214548da7a05f606a9e8cc21da030278808dcfddafa76177c183e84915723a4"
    }
  },
  "separate_late_dcr": {
    "argv": [
      "--p123-late-dcr"
    ],
    "counts": {
      "checks": 94906,
      "cycles": 1581,
      "challenge_cycle": 1568,
      "original_p122_paid": 1,
      "actual_sealed_dcr_offer": 1,
      "control_takes": 0,
      "revoke_writes": 0,
      "revoke_ack": 0,
      "retained_audit_mask": 3,
      "retained_source": 1
    },
    "exit_code": 0,
    "stdout_sha256": "20722068124ecb9930260f8a01fe7607345ddbd7f179df5bfc256015f02be6d8",
    "counted_in_named": false
  },
  "native_checks": 408995,
  "direct_exit_ledger_sha256": "83ad33213bc897d5fe5d91439a432a38a1adfe187d72057c6b247350b40ca9ea"
}''')

# Avoid a repository-local pyc or another checkout's import resolution. The
# exact top module and DV projector both have tracked SHA-256 pins. Only this
# step has the explicit scripts path, and the pinned Python observes -B.
ISOLATED_DV = """import sys, types
from hashlib import sha256
from pathlib import Path
scripts, top_name, top_sha, driver, driver_sha, *argv = sys.argv[1:]
sys.path.insert(0, scripts)
def exact(path, stamp):
    body = Path(path).read_bytes()
    if sha256(body).hexdigest() != stamp:
        raise SystemExit('P123 projector changed during execution')
    return compile(body, path, 'exec', dont_inherit=True)
top = str(Path(scripts) / (top_name + '.py'))
module = types.ModuleType(top_name)
module.__file__ = top
exec(exact(top, top_sha), module.__dict__)
sys.modules[top_name] = module
sys.argv = [driver, *argv]
exec(exact(driver, driver_sha), {'__name__': '__main__', '__file__': driver})
"""


class GateError(RuntimeError):
    """A frozen input or the fresh P123 result failed to qualify."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    return sha256(body).hexdigest()


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P122 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published P122 runner changed")
    p122 = {"__file__": str(path), "__name__": "_p123_private_p122_workflow"}
    exec(compile(body, str(path), "exec", dont_inherit=True), p122)
    require(p122["ROOT"] == ROOT and p122["RUNNER"] == ANCESTOR and p122["MODES"] == MODES,
            "changed P122 profile")
    p121, p120, p121_direct = p122["old_workflow"]()
    require(p120["git_blob"](path) == ANCESTOR_GIT, "wrong P122 runner Git object")
    return p122, p121, p120, p121_direct, p122["measured_seal"](p120)


def active_roles(p122, previous):
    old_pair = {f'{p122["DIR"]}/VX_{p122["TARGET"]}.sv', f'{p122["DIR"]}/{p122["TOP"]}.sv'}
    new_paths = {f"{DIR}/{PROJECTION[key]}" for key in ("auditor", "top", "board")}
    prior = set(previous["active_generated_roles"])
    require(old_pair <= prior and new_paths.isdisjoint(prior), "overlapping old and new active generation")
    return sorted((prior - old_pair) | new_paths)


def measured_seal(p122, p120, previous):
    d = DIRECT
    require(isinstance(d, dict), "P123 direct four-mode measurement is not sealed")
    hashes = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256",
              "model_inventory_sha256", "binary_sha256", "actual_verfiles_sha256",
              "direct_archive_sha256", "direct_exit_ledger_sha256", "direct_archive_members_sha256",
              "direct_archive_manifest_sha256", "compile_log_sha256", "strict_driver_log_sha256")
    roles = previous["role_counts"] | {"generated": previous["role_counts"]["generated"] + 1}
    require(all(HEX.fullmatch(d.get(key, "")) for key in hashes)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["source"] != PARENT
            and d["explicit_hdl"] == previous["explicit_hdl"] + 1
            and d["role_counts"] == roles and d["opened_count"] == sum(roles.values())
            and d["active_generated_roles"] == active_roles(p122, previous)
            and d["ordered_includes"] == previous["ordered_includes"]
            and d["warning_blocks"] == list(p120["WARNING_BLOCKS"]) == previous["warning_blocks"]
            and d["min_sampled_free_bytes"] >= p120["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= p120["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"],
            "unbound direct source/actual open/resource/warning evidence")
    require(set(d["assets"]) == {OWNER, *GENERATORS.values()}
            and all(len(stamps) == 2 and OID.fullmatch(stamps[0]) and HEX.fullmatch(stamps[1])
                    for stamps in d["assets"].values())
            and set(d["recipe"]) == GENERATORS.keys()
            and all(HEX.fullmatch(entry["stdout_sha256"]) for entry in d["recipe"].values())
            and all(d[key].keys() == p122["DEPS"] for key in ("dep_count", "direct_deps", "normalized_deps"))
            and all(HEX.fullmatch(stamp) for key in ("direct_deps", "normalized_deps") for stamp in d[key].values()),
            "unbound projected assets, inverse or compiler dependency")
    require(tuple(d["modes"]) == tuple(MODES)
            and all(entry["argv"] == list(MODES[key]) and entry["exit_code"] == 0
                    and entry["checks"] > 0 and entry["cycles"] > 0 and HEX.fullmatch(entry["stdout_sha256"])
                    for key, entry in d["modes"].items())
            and sum(entry["checks"] for entry in d["modes"].values()) == d["native_checks"],
            "unsealed or incomplete mounted mode receipts")
    late = d["separate_late_dcr"]
    counts = late["counts"]
    require(late["argv"] == ["--p123-late-dcr"] and late["exit_code"] == 0
            and late["counted_in_named"] is False and HEX.fullmatch(late["stdout_sha256"])
            and 0 < counts["challenge_cycle"] < counts["cycles"] and counts["checks"] > 0
            and all(counts.get(name) == value for name, value in {
                "original_p122_paid": 1, "actual_sealed_dcr_offer": 1, "control_takes": 0,
                "revoke_writes": 0, "revoke_ack": 0, "retained_audit_mask": 3, "retained_source": 1,
            }.items()), "unsealed independent noncounted late-DCR observation")
    return d


def source_inventory(p122, p122_direct, p121, p120, p121_direct, p112, p106, p105, direct):
    policies, _, old_files, old_seen = p122["source_inventory"](
        p121, p120, p121_direct, p112, p106, p105, p122_direct
    )
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 272 and RUNNER not in old_seen
            and old_seen.keys().isdisjoint(additions), "unbound exact P122 source scope")
    pins = old_seen | {key: stamp[1] for key, stamp in additions.items()}
    files = old_files | {key: p105["canonical"](ROOT / key) for key in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 276 and len(seen) == len(files) == 277
            and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(p120["git_blob"](files[key]) == stamp[0] for key, stamp in additions.items())
            and p105["ledger"](pins) == direct["source_ledger"], "new or inherited tracked source changed")
    return policies, pins, files, seen


def probes(p122, p121, p120, p112, p106, p105, p103, out, rs, receipt, phase):
    probe, inherited = p122["probes"](p121, p120, p112, p106, p105, p103, out, rs, receipt, phase)
    split = inherited.index("lint")
    require(len(inherited) == 90 and split == 78
            and inherited[split-len(p122["PROJECT_STEPS"]):split] == p122["PROJECT_STEPS"]
            and inherited[split:split+4] == ("lint", "translate", "strict-driver", "compile")
            and inherited[-4:] == ("git-root-after", "git-head-after", "git-status-after", "git-index-after"),
            "changed inherited ordered subprocess scope")
    plan = (*inherited[:split], *STEPS, *inherited[split:])
    require(len(plan) == len(set(plan)) == 93, "ambiguous fresh subprocess plan")
    probe.plan = plan
    return probe, plan


def prepare(p122, p122_direct, p121, p120, p121_direct, p112, p106, p105, project, pins, policies, direct):
    base, includes, old_cpp, inherited, wsu, core = p122["prepare"](
        p121, p120, p121_direct, p112, p106, p105, project, pins, policies, p122_direct
    )
    require(len(base) == len(set(base)) == p122_direct["explicit_hdl"]
            and len(inherited) == len(p122_direct["active_generated_roles"])
            and (len(project.generated), len(project.generated_ledger())) == p122["EXPECTED_GENERATION"][2:],
            "wrong actual freshly generated P122 preparation")
    ancestor = project.out / p122["DIR"]
    old_top = ancestor / ("VX_" + p122["TARGET"] + ".sv")
    old_board = ancestor / (p122["TOP"] + ".sv")
    outdir = project.out / DIR
    outdir.mkdir()
    recipe, expected = direct["recipe"], {}
    for role, source in (("auditor", ROOT / OLD_AUDITOR), ("top", old_top)):
        bound = recipe[role]
        record, filename = bound["stdout"], PROJECTION[role]
        require(filename == bound["file"] and set(record) == {"input", "output", "edits", "inverse"}
                and type(record["edits"]) is int and record["edits"] > 0 and record["inverse"] is True
                and p105["digest"](p105["canonical"](source)) == record["input"]
                and HEX.fullmatch(record["output"]), "unbound P123 exact inverse projection")
        raw = project.probe.step("derive-p123-" + role,
            (project.python, "-I", "-S", "-B", ROOT / GENERATORS[role], source, outdir / filename),
            timeout=35, exact_stdout=bound["stdout_sha256"])
        require(json.loads(raw) == record, "changed actual inverse projection receipt")
        expected[filename] = record["output"]

    dv = recipe["dv"]
    new_board = PROJECTION["board"]
    require(old_cpp.parent == old_board.parent == ancestor
            and dv["input"] == {path.name: p105["digest"](p105["canonical"](path)) for path in (old_board, old_cpp)}
            and set(dv["files"]) == set(dv["edits"]) == {new_board, CPP}
            and all(HEX.fullmatch(dv["files"][name]) and type(dv["edits"][name]) is int
                    and dv["edits"][name] > 0 for name in (new_board, CPP)),
            "unbound exact P122 board or C++ ancestor")
    top_projector = p105["canonical"](ROOT / GENERATORS["top"])
    require(top_projector.parent == ROOT / "hw/scripts"
            and project.probe.env.get("PYTHONDONTWRITEBYTECODE") == "1"
            and "PYTHONPATH" not in project.probe.env, "unexpected interpreter import environment")
    raw = project.probe.step("derive-p123-dv",
        (project.python, "-I", "-S", "-B", "-c", ISOLATED_DV, top_projector.parent, top_projector.stem,
         pins[GENERATORS["top"]], ROOT / GENERATORS["dv"], pins[GENERATORS["dv"]], ancestor, outdir),
        timeout=35, exact_stdout=dv["stdout_sha256"])
    require(raw == "".join(f"{name} {dv['files'][name]} {dv['edits'][name]} inverse verified\n"
                          for name in (new_board, CPP)), "changed actual joint inverse verification receipts")
    fresh = project.remember(outdir, expected | dv["files"])

    swaps = {ROOT / OLD_AUDITOR: fresh[AUDITOR], old_top: fresh[PROJECTION["top"]], old_board: fresh[new_board]}
    require(len(swaps) == 3 and swaps.keys() <= set(base)
            and swaps.keys() & set(inherited) == {old_top, old_board}
            and ROOT / p122["OWNER"] in base, "unbound P122 selected auditor or composition replacement")
    hdl = (*(swaps.get(path, path) for path in base), ROOT / OWNER)
    opened = (*(swaps.get(path, path) for path in inherited), fresh[AUDITOR])
    prior_dirs, prior_files = p122["EXPECTED_GENERATION"][2:]
    require(len(hdl) == len(set(hdl)) == direct["explicit_hdl"] and len(includes) == 11
            and len(opened) == len(set(opened)) == direct["role_counts"]["generated"]
            and sorted(path.relative_to(project.out).as_posix() for path in opened) == direct["active_generated_roles"]
            and (len(project.generated), len(project.generated_ledger())) == (prior_dirs + 1, prior_files + 4)
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, fresh[CPP])),
            "wrong exact P123 active physical source or generation inventory")
    return hdl, includes, fresh[CPP], opened, wsu, core


def model_helpers(p122, p121, p120, direct):
    rebind = p122["rebind"]
    p123_model = dict(p122, TARGET=TARGET, TOP=TOP, MODEL=MODEL, DIR=DIR, CPP=CPP,
                      OWNER=OWNER, OLD_OWNER=p122["OWNER"], EXPECTED_OPENS=direct["role_counts"])
    local, prior_results = rebind(p122, p123_model, "model_helpers")(p121, p120)
    prior_opens = local["opened_inputs"]

    def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
        found, stamps = prior_opens(p105, raw, argv, pins, generated, tool_paths, rs, proof)
        require({"repository/" + p121["OWNER"], f"{DIR}/{AUDITOR}"} <= found.keys()
                and "repository/" + OLD_AUDITOR not in found
                and f'{p122["DIR"]}/VX_{p122["TARGET"]}.sv' not in found
                and f'{p122["DIR"]}/{p122["TOP"]}.sv' not in found,
                "old auditor/composition opened or real revocable record/abort missing")
        return found, stamps

    def results(p112, mode, raw, proof):
        row = prior_results(p112, mode, raw, proof)
        paid = int(mode == "upper_b_read_media_error")
        hold = row.get("audit_revoke_held", -1)
        require(all(row.get(key) == paid for key in REVOKE_COUNTS)
                and (hold >= 8 if paid else hold == 0) and row.get("qualified_final") == paid,
                f"{mode}: missing paid selected audit revocation/peer preservation or unrelated-case isolation")
        return row

    local["opened_inputs"] = opened_inputs
    return local, results


def verify(args, out, receipt, phase, p122, p121, p120, p121_direct, p122_direct, direct):
    # Reuse the exact P122 subprocess, resource, model, strict C++,
    # serialized compiler, postflight and byte-checked archive mechanics.
    # Only predecessor contexts, projection and P123 receipt checks differ.
    p112, _, p105 = p120["load_workflow"]()
    model, results = model_helpers(p122, p121, p120, direct)
    prior_dirs, prior_files = p122["EXPECTED_GENERATION"][2:]
    bound = dict(p122, TOP=TOP, TARGET=TARGET, MODEL=MODEL, DIR=DIR, CPP=CPP, ANCESTOR_SHA=ANCESTOR_SHA,
        EXPECTED_GENERATION=(prior_dirs, prior_files, prior_dirs + 1, prior_files + 4),
        source_inventory=lambda *params: source_inventory(p122, p122_direct, *params),
        probes=lambda *params: probes(p122, *params),
        prepare=lambda *params: prepare(p122, p122_direct, *params),
        model_helpers=lambda old, helpers: (model, results))
    p122["rebind"](p122, bound, "verify")(args, out, receipt, phase, p121, p120, p121_direct, direct)

    # These text-parser controls do not count as simulations or as the
    # separate compiled causal-control/late-DCR evidence.
    for mode, result in receipt["modes"].items():
        label = "simulate-" + mode.replace("_", "-")
        log = p105["canonical"](out / receipt["steps"][label]["log"])
        body = log.read_bytes()
        require(sha(body) == result["stdout_sha256"], "changed actual result at revocation parser postflight")
        raw = body.decode("utf-8", errors="strict")
        keys = (*REVOKE_COUNTS, "audit_revoke_held", "qualified_final")
        wrong = {}
        for key in keys:
            needle = f" {key}={result['counts'][key]}"
            wrong["changed_" + key] = raw.replace(needle, needle + "1", 1)
        require(all(value != raw for value in wrong.values()), "unexercised revocation parser control")
        result["rejected_result_controls"] += p105["parse_controls"](
            lambda value: results(p112, mode, value, direct), wrong)
        require(p105["digest"](log) == result["stdout_sha256"], "changed raw evidence after parser controls")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    phase, out = ["preflight"], None
    receipt = {"schema_version": 1, "target": "wave16-dxa-stock-failed-source-audit-revoke",
               "scope": "Optional selected old audit authorization only; no lender, scope, media or peer release.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False,
               "separate_late_dcr_control_counted": False}
    try:
        p122, p121, p120, p121_direct, p122_direct = old_workflow()
        direct = measured_seal(p122, p120, p122_direct)
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "requires a canonical out-of-checkout path")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "requires a fresh empty output directory")
        out = target
        verify(args, out, receipt, phase, p122, p121, p120, p121_direct, p122_direct, direct)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            tarfile.TarError) as exc:
        receipt["failure"] = {"phase": phase[0], "reason": str(exc), "code": getattr(exc, "code", "unqualified")}
        print(f"P123 failed-source audit revocation [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P123 failed-source audit revocation {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
