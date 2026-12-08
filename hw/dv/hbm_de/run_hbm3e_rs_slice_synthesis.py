#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Standalone RS slice port generic mapping and bounded post-reset SAT checks."""
import argparse
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys

RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[3]
TOP = "VX_hbm3e_rs_slice_backing_port"
RTL_ROLE = f"hw/rtl/hbm3e/{TOP}.sv"
SUPPORT = RUNNER.with_name("run_hbm3e_axi_window_synthesis.py")
SUPPORT_SHA = "4106dd85cd90fdf07371fea3a5329b8b31a8a46c6bb07874be466b2eb98f1232"
RTL_SHA = "d80d67a91c51ea6b37a0cabafac4c11206fd0069c60da753991ad530af3a99c8"
GEOMETRY = {
    "local_wide": (8, " -G PARTITION_BITS=8 -G TRUSTED_PARTITION=50 -G WINDOW_BASE=48'h00005123b180 -G WINDOW_END=48'h00005123b2c0", 3182, 1175),
    "end_of_aperture": (3, " -G PARTITION_BITS=3 -G TRUSTED_PARTITION=7 -G WINDOW_BASE=48'h00007fffff80 -G WINDOW_END=48'h000080000000", 3127, 1175),
    "default_inert": (8, "", 1574, 517),
}
SAT_RESET = "-seq 4 -set-at 1 reset 1 -set-at 2 reset 0 -set-at 3 reset 0 -set-at 4 reset 0"
MOUNT_REQUEST = ("-set media_open 1 -set slice_req_valid 1 -set fg_req_ready 0 -set fg_rsp_valid 0 "
                 "-set slice_rsp_ready 0 -set slice_req_write 0 -set slice_req_id 8'h5a")
GATE_EXPECT = {
    "last_legal": (0x7fffffc0, 7, 0, True),
    "beyond_aperture": (0x80000000, 7, 0, False),
    "high_alias": (0x10007fffffc0, 7, 0, False),
    "wrong_partition": (0x7fffffc0, 6, 0, False),
    "prepoisoned_read": (0x7fffffc0, 7, 1, False),
}

def utility():
    import hashlib
    if SUPPORT.is_symlink() or hashlib.sha256(SUPPORT.read_bytes()).hexdigest() != SUPPORT_SHA:
        raise RuntimeError("shared synthesis utilities differ from the reviewed source")
    spec = importlib.util.spec_from_file_location("aigpu_pinned_synth_utility", SUPPORT)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load synthesis utilities")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod

def expected_ports(partition):
    pins = {}
    groups = {
        "input": "clk reset media_open slice_req_valid slice_req_write slice_req_id:8 slice_req_addr:48 slice_req_data:512 slice_req_strobe:64 slice_req_partition:P slice_req_poison slice_rsp_ready fg_req_ready fg_rsp_valid fg_rsp_write fg_rsp_tag:8 fg_rsp_data:512 fg_rsp_corrected fg_rsp_error",
        "output": "slice_req_ready slice_rsp_valid slice_rsp_id:8 slice_rsp_addr:48 slice_rsp_data:512 slice_rsp_error slice_rsp_poison fg_req_valid fg_req_write fg_req_beat:25 fg_req_tag:8 fg_req_data:512 fg_req_strobe:64 fg_rsp_ready protocol_fault",
    }
    for direction, names in groups.items():
        for token in names.split():
            key, _, bits = token.partition(":")
            pins[key] = (direction, partition if bits == "P" else int(bits or "1"))
    return pins

def inspect(U, path, work, origins, part, cells, flops, mapped):
    raw = json.loads(path.read_bytes())
    U.require(raw.get("creator") == U.YOSYS_VERSION and set(raw["modules"]) == {TOP}, "unbound netlist top")
    m = raw["modules"][TOP]
    U.check_ports(m, expected_ports(part), TOP)
    U.require(not any(int(str(m.get("attributes", {}).get(k, "0")), 2) for k in ("blackbox", "whitebox")), "black/white box")
    kinds = Counter(v["type"] for v in m["cells"].values())
    U.require(not any("latch" in k.lower() for k in kinds), "inferred latch")
    if mapped:
        U.require(all(k in U.COMB or U.SEQ.fullmatch(k) for k in kinds), "unresolved or non-generic cell")
        U.require(sum(kinds.values()) == cells and sum(n for k,n in kinds.items() if U.SEQ.fullmatch(k)) == flops,
                  "changed pinned generic inventory")
    normalized = U.normalize_design(raw, work, origins)
    data = (json.dumps(normalized, sort_keys=True, separators=(",", ":")) + "\n").encode()
    out = path.with_name(path.stem + ".normalized.json")
    U.write_bytes(out, data)
    return {"sha256": U.sha256(out), "cell_histogram": dict(sorted(kinds.items())), "ports": len(m["ports"])}

def assert_sat(U, yosys, env, out, work, label, script, timeout, address=None, steps=4):
    command = work / f"{label}.ys"
    U.write_bytes(command, script.encode())
    log, _ = U.run_tool([str(yosys), "-Q", "-s", command.name], work, f"{label}.log", timeout, env, out)
    U.require("SAT proof finished - no model found: SUCCESS!" in log and "FAIL!" not in log, "bounded SAT did not succeed")
    if address is not None:
        qualifier = f"Import set-constraint: \\slice_req_addr = 48'{address:048b}"
        U.require(qualifier in log, "SAT did not import the intended 48-bit address")
    return {"command_sha256": U.sha256(command), "log_sha256": U.sha256(work / f"{label}.log"),
            "steps": steps, "reset_step": 1, "address": address}

def correction_cases(U, yosys, env, out, work, timeout):
    addr = 0x7fffffc0
    header = f"read_json mapped.json\nhierarchy -check -top {TOP}\nsat -verify "
    common = ("-set-at 1 reset 1 -set-at 2 reset 0 -set-at 3 reset 0 -set media_open 1 "
              "-set slice_req_valid 1 -set slice_req_addr 48'h00007fffffc0 -set slice_req_partition 3'h7 "
              "-set slice_req_poison 0 -set slice_req_id 8'h5a -set slice_req_write 1 -set fg_req_ready 1 "
              "-set fg_rsp_write 1 -set fg_rsp_tag 8'h5a -set fg_rsp_error 0 -set fg_rsp_data 512'b0 "
              "-set slice_rsp_ready 0 -set-at 1 fg_rsp_valid 0 -set-at 2 fg_rsp_valid 0 -set-at 3 fg_rsp_valid 0 ")
    result = {}
    for name, strobe in (("full", 0xffffffffffffffff), ("noop", 0), ("partial", 1)):
        mask = f"-set slice_req_strobe 64'h{strobe:016x} "
        accepted = ("-prove-skip 2 -prove fg_req_valid 1 -prove fg_req_write 1 -prove fg_req_tag 8'h5a "
                    f"-prove fg_req_strobe 64'h{strobe:016x} -prove fg_req_beat 25'h1ffffff")
        result[f"{name}_write_admitted"] = assert_sat(U,yosys,env,out,work,f"{name}-write-accepted",
            header+"-seq 3 "+common+mask+accepted+"\n",timeout,addr,3)
        trajectory = (header+"-seq 6 "+common+mask+
                      "-set-at 4 reset 0 -set-at 5 reset 0 -set-at 6 reset 0 "
                      "-set-at 4 fg_rsp_valid 1 -set-at 4 fg_rsp_corrected 1 -set-at 6 fg_rsp_valid 0 ")
        quiet_t5 = "-set-at 5 fg_rsp_valid 0 -prove-skip 4 "
        if name == "partial":
            check = "-prove slice_rsp_valid 1 -prove slice_rsp_error 0 -prove slice_rsp_poison 0 -prove slice_rsp_data 512'b0 -prove protocol_fault 0"
            result["partial_corrected_result"] = assert_sat(U,yosys,env,out,work,"partial-corrected",
                trajectory+quiet_t5+check+"\n",timeout,addr,6)
        else:
            check = "-prove slice_rsp_valid 0 -prove protocol_fault 1"
            result[f"{name}_false_correction_does_not_retire"] = assert_sat(U,yosys,env,out,work,
                f"{name}-false-correction",trajectory+quiet_t5+check+"\n",timeout,addr,6)
            check = ("-set-at 5 fg_rsp_valid 1 -set-at 5 fg_rsp_corrected 0 -prove-skip 5 -prove slice_rsp_valid 1 "
                     "-prove slice_rsp_error 1 -prove slice_rsp_poison 1 -prove slice_rsp_data 512'b0 -prove protocol_fault 1 "
                     "-prove slice_rsp_id 8'h5a -prove slice_rsp_addr 48'h00007fffffc0")
            result[f"{name}_matching_echo_retires_with_poison"] = assert_sat(U,yosys,env,out,work,
                f"{name}-actual-match",trajectory+check+"\n",timeout,addr,6)
    return result


def run(args, U, out, report):
    source = ROOT / RTL_ROLE
    U.require(source.is_file() and source.resolve(strict=True) == source and U.sha256(source) == RTL_SHA,
              "source is not the exact live leaf")
    stage = out / "inputs"
    stage.mkdir()
    staged = stage / source.name
    U.write_bytes(staged, source.read_bytes())
    suite, tools = U.tool_bundle(args)
    home, tmp = out/"home",out/"tmp"
    home.mkdir()
    tmp.mkdir()
    env = {"PATH":str(suite/"bin")+os.pathsep+os.defpath,"LC_ALL":"C","LANG":"C","HOME":str(home),"TMPDIR":str(tmp)}
    yosys,abc,slang = (tools[x] for x in ("bin/yosys","bin/yosys-abc","share/yosys/plugins/slang.so"))
    version, _ = U.run_tool([str(yosys),"-V"],out,"yosys-version.log",10,env,out)
    abc_version, _ = U.run_tool([str(abc),"-c","version"],out,"abc-version.log",10,env,out)
    U.require(version.strip()==U.YOSYS_VERSION and abc_version.splitlines().count(U.ABC_VERSION)==1,"wrong tool version")
    origins = {staged: RTL_ROLE, tools["share/yosys/techmap.v"]: "TOOL/share/yosys/techmap.v"}
    report.update(rtl_sha256=RTL_SHA, support_sha256=SUPPORT_SHA, self_sha256=U.sha256(RUNNER), tools=U.TOOL_SHA256,
                  versions={"yosys":U.YOSYS_VERSION,"abc":U.ABC_VERSION},
                  scope="generic standalone leaf mapping and bounded three-to-six-step SAT, not P2/physical/timing",
                  cases={})
    for label, (part, params, cells, flops) in GEOMETRY.items():
        rows=[]
        for rep in ("a","b"):
            work=out/f"{label}-{rep}"
            work.mkdir()
            abc_script=work/"abc-combinational.script"
            U.write_bytes(abc_script,U.ABC_SCRIPT)
            flow=(f"read_slang -D SYNTHESIS --keep-hierarchy --top {TOP}{params} ../inputs/{source.name}\n"
                  f"hierarchy -check -top {TOP}\nproc\nopt\ncheck -assert\nwrite_json elaborated.json\n"
                  f"synth -top {TOP} -noabc\nabc -exe {abc} -script {abc_script}\nopt_clean\ncheck -assert\n"
                  f"stat -top {TOP}\nwrite_json mapped.json\n")
            U.write_bytes(work/"flow.ys",flow.encode())
            log,_=U.run_tool([str(yosys),"-Q","-m",str(slang),"-s","flow.ys"],work,"mapping.log",args.timeout,env,out)
            observed=U.transcript_summary(log,abc_script)
            elaborated=inspect(U,work/"elaborated.json",work,origins,part,cells,flops,False)
            mapped=inspect(U,work/"mapped.json",work,origins,part,cells,flops,True)
            rows.append({"elaborated":elaborated,"mapped":mapped,"abc":observed})
        U.require(rows[0]==rows[1],"repeat generic mapping differed")
        work=out/f"{label}-a"
        miter=(f"read_json elaborated.json\nrename {TOP} leaf_gold\nread_json mapped.json\nrename {TOP} leaf_gate\n"
               "miter -equiv -flatten leaf_gold leaf_gate check_miter\nhierarchy -check -top check_miter\nopt_clean\n"
               "sat -verify -seq 4 -set-def-inputs -set-at 1 in_reset 1 -set-at 2 in_reset 0 -set-at 3 in_reset 0 "
               "-set-at 4 in_reset 0 -prove-skip 1 -prove trigger 0 -show-inputs\n")
        proofs={"mapped_vs_elaborated":assert_sat(U,yosys,env,out,work,"bounded-miter",miter,args.timeout)}
        front=f"read_json mapped.json\nhierarchy -check -top {TOP}\nsat -verify {SAT_RESET} "
        if label=="default_inert":
            prop="-prove-skip 1 -prove slice_req_ready 0 -prove fg_req_valid 0 -prove slice_rsp_valid 0 -show-inputs"
            proofs["inert_admissions"]=assert_sat(U,yosys,env,out,work,"inert-bounded",front+prop+"\n",args.timeout)
        if label=="end_of_aperture":
            for name,(addr,partition,poison,legal) in GATE_EXPECT.items():
                req=f"-set slice_req_addr 48'h{addr:012x} -set slice_req_partition 3'h{partition:x} -set slice_req_poison {poison} "
                result=("-prove fg_req_valid 1 -prove fg_req_beat 25'h1ffffff -prove fg_req_tag 8'h5a -prove slice_rsp_valid 0"
                        if legal else f"-prove fg_req_valid 0 -prove slice_rsp_valid 1 -prove slice_rsp_error 1 -prove slice_rsp_poison 1 "
                        f"-prove slice_rsp_id 8'h5a -prove slice_rsp_addr 48'h{addr:012x} -prove slice_rsp_data 512'b0")
                proofs[name]=assert_sat(U,yosys,env,out,work,name,front+MOUNT_REQUEST+" -prove-skip 2 -show-inputs "+req+result+"\n",
                                        args.timeout,addr)
            proofs.update(correction_cases(U,yosys,env,out,work,args.timeout))
        report["cases"][label]={"exact_repeat":True,"maps":rows[0],"bounded_sat":proofs,"generic_cells":cells,"flip_flops":flops}
    U.require(U.sha256(source)==U.sha256(staged)==RTL_SHA and U.fingerprints(tools)==U.TOOL_SHA256
              and U.sha256(SUPPORT)==SUPPORT_SHA and report["self_sha256"]==U.sha256(RUNNER),"measured input drift")
    U.check_budget(out)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for value in ("yosys","abc","slang-plugin","out-dir"):
        parser.add_argument("--"+value,type=Path,required=True)
    parser.add_argument("--timeout",type=int,default=90)
    args=parser.parse_args()
    if not 1<=args.timeout<=180:
        parser.error("timeout outside checked range 1..180")
    sys.dont_write_bytecode=True
    U=utility()
    out=U.prepare_output(args.out_dir)
    report={"schema_version":1,"outcome":"fail"}
    try:
        U.require(shutil.disk_usage(out).free>=U.MIN_START_FREE,"insufficient initial storage")
        run(args,U,out,report)
        report["outcome"]="pass"
    except (U.GateError,OSError,ValueError,KeyError) as e:
        report.update(error=str(e))
    U.write_bytes(out/"summary.json",(json.dumps(report,indent=2,sort_keys=True)+"\n").encode())
    print("RS slice synthesis "+report["outcome"].upper()+": summary.json")
    return 0 if report["outcome"]=="pass" else 1

if __name__=="__main__":
    sys.exit(main())
