#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the actual product-top file-fed simulator in a configured scratch tree."""
import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import resource
import runpy
import shlex
import shutil
import subprocess
import time

TOP="VX_dxa_v2_guarded_cold_kpair_tile"
MODEL="V"+TOP
SIM=Path("sim/common/dxa_cold_kpair")
PRIOR=Path("hw/dv/hbm_de/run_p158_tmem_i8_kpair.py")
PRIOR_SHA="ec58eddd8a24ea90a0312a1e8b8706e83857acf1964cdd6aff57e48d5a833e61"
RTL=Path("hw/rtl")
SUPERVISOR = Path(__file__).resolve().parents[3] / "sw/common/dxa_process.py"
SUPERVISOR_SHA256 = sha256(SUPERVISOR.read_bytes()).hexdigest()
RUN_LOGGED = runpy.run_path(str(SUPERVISOR))["run_logged"]
BUILD_SCRIPT = Path(__file__).absolute()
BUILD_SCRIPT_SHA256 = sha256(BUILD_SCRIPT.read_bytes()).hexdigest()
HOST_PATH = SUPERVISOR.with_name("dxa_cold_product.py")
HOST_SHA256 = sha256(HOST_PATH.read_bytes()).hexdigest()
HOST_ROLES = runpy.run_path(str(HOST_PATH))
COMPILE_LIMIT = {"strict": 900, "serial-extended": 1350}
TRANSLATE_LIMIT = 230


def h(f):
    with f.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()


def git(root,*args):
    return subprocess.check_output(("/usr/bin/git","-C",str(root),*args),text=True).strip()


P246_RTL_ROSTER_SHA="18069fc48c17dcc51c1492de76fe66b905925928f312508c0446a00f1d3ede28"


P247_RTL_ROSTER_SHA="d9bfc7a650966a3976421c4059c3284e890863381842c8585ad49317be4f7511"
FAILURE_MANIFEST=SIM/"product-read-failure-rtl.json"
FAILURE_OWNER="hw/rtl/dxa/v2/VX_dxa_v2_second_read_failure_owner.sv"


def product_roles_ok(names,source_windows):
    if len(set(names))!=len(names) or not names or Path(names[-1]).stem!=TOP:
        return False
    if len(names)==129:
        return not source_windows
    return len(names)==133 and sha256(("\n".join(names)+"\n").encode()).hexdigest()==P246_RTL_ROSTER_SHA


def verify_supervisor(source):
    script = source / SIM / "build_dxa_cold_kpair_sim.py"
    if script != BUILD_SCRIPT or script.resolve(strict=True) != script or h(script) != BUILD_SCRIPT_SHA256:
        raise ValueError("the loaded builder must match the exact product source")
    host = source / "sw/common/dxa_cold_product.py"
    if host != HOST_PATH or host.resolve(strict=True) != host or h(host) != HOST_SHA256:
        raise ValueError("the loaded host role table must match the exact product source")
    path = source / "sw/common/dxa_process.py"
    if path != SUPERVISOR or path.resolve(strict=True) != path or h(path) != SUPERVISOR_SHA256:
        raise ValueError("the loaded DXA supervisor must match the exact product source")


def run_stage(out, commands, name, args, limit, profile):
    """Keep partial logs and the exact failed command outside any success receipt."""
    log = out / (name + ".log")
    argv = list(map(str, args))
    start = time.monotonic_ns()
    failure = None
    code = None
    try:
        code, failure = RUN_LOGGED(argv, cwd=out, output=log, timeout=limit)
    except (OSError, subprocess.SubprocessError, RuntimeError) as error:
        failure = str(error)
    commands[name] = {
        "argv": argv, "exit_code": code, "output_sha256": h(log) if log.is_file() else None,
        "timeout_seconds": limit, "elapsed_ns": time.monotonic_ns() - start,
        "peak_child_kib_so_far": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        "disk_free_after": shutil.disk_usage(out).free,
    }
    # Include startup, output capture and reaping in the same budget. A
    # zero exit by itself does not establish an on-time completed stage.
    if not failure and code == 0 and not 0 < commands[name]["elapsed_ns"] <= limit * 10**9:
        failure = "could not establish completion within the stage deadline"
    if failure or code != 0:
        reason = failure or f"exited {code}"
        record = dict(resource_profile=profile, stage=name, reason=reason, commands=commands)
        (out / "build-failure.json").write_text(json.dumps(record, indent=2) + "\n")
        raise RuntimeError(f"{name} {reason}; see {log}")
    return log.read_bytes()


def product_manifest(source,source_windows,read_failure):
    rows=json.loads((source/SIM/"product-rtl.json").read_text())
    if not product_roles_ok([name for name,_ in rows],source_windows):
        raise ValueError("wrong product HDL closure")
    if not read_failure:
        return rows,None
    path=source/FAILURE_MANIFEST
    if path.resolve(strict=True)!=path or not path.is_file():
        raise ValueError("second-read failure manifest must be an exact regular source role")
    raw=path.read_bytes()
    extra=json.loads(raw)
    if not source_windows or extra!=[[FAILURE_OWNER,h(source/FAILURE_OWNER)]]:
        raise ValueError("expected the exact second-read failure owner")
    rows[-1:-1]=extra
    roster=("\n".join(name for name,_ in rows)+"\n").encode()
    if len(rows)!=134 or sha256(roster).hexdigest()!=P247_RTL_ROSTER_SHA:
        raise ValueError("wrong second-read failure HDL closure")
    return rows,sha256(raw).hexdigest()


def build(source,config,out,ver,write_error_close,result_egress,second_slot,raw_profile,paid_lease_retire,paid_source_retire,paid_boot_rearm,second_stock_lease,require_import_write_origin=False,second_import=False,second_readback=False,second_compute=False,second_writeback=False,second_result_readback=False,second_result_auth=False,second_result_write=False,second_result_verify=False,second_result_write_close=False,second_host_result=False,second_tmem_lease_retire=False,second_source_windows=False, *, second_read_failure=False, second_source_error_revoke=False, resource_profile="strict"):
    if second_source_error_revoke and not second_read_failure:
        raise ValueError("source error revocation requires the paid second read failure diagnostic")
    if second_read_failure and not second_source_windows:
        raise ValueError("second read failure diagnostics require paired second source windows")
    if second_source_windows and not second_tmem_lease_retire:
        raise ValueError("second source windows require the complete paid second TMEM retirement configuration")
    verify_supervisor(source)
    if resource_profile not in COMPILE_LIMIT:
        raise ValueError("unknown resource profile")
    commands = {}

    def run(name, args, limit=180):
        return run_stage(out, commands, name, args, limit, resource_profile)

    if out.is_relative_to(source) or config.is_relative_to(source) or any(out.iterdir()):
        raise ValueError("requires a clean out-of-tree build and an empty evidence directory")
    head=git(source,"rev-parse","HEAD")
    if git(source,"status","--porcelain","--untracked-files=all"):
        raise ValueError("product simulator source must be an exact clean checkout")
    cfg=(config/"config.mk").read_text()
    if not (re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",cfg,re.M)
            and re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",cfg,re.M)):
        raise ValueError("requires RV64 B2 tile configuration")
    manifest,failure_manifest_sha=product_manifest(source,second_source_windows,second_read_failure)
    ordered=[]
    for name,digest in manifest:
        p=source/name
        if not p.is_relative_to(source/RTL) or p.resolve(strict=True)!=p or h(p)!=digest:
            raise ValueError("changed product HDL role: "+name)
        ordered.append(p)
    if h(source/PRIOR)!=PRIOR_SHA:
        raise ValueError("changed split-Verilator recipe")
    prior=runpy.run_path(str(source/PRIOR))
    tool=run("verilator-version",[ver,"--version"])
    if not tool.startswith(b"Verilator 5.050 "):
        raise ValueError("requires the pinned Verilator release")
    vr=(ver.parent/"../share/verilator").resolve(strict=True)
    rtl=source/RTL; obj=out/"obj"
    vlt=source/"hw/unittest/verilator.vlt.in"
    parameters=["-GALLOW_EXPORT_WRITE_MEDIA_CLOSE=1'b1"] if write_error_close else []
    host_definitions=["-DAIGPU_DXA_STOCK_WRITE_ERROR_CLOSE=1"] if write_error_close else []
    if result_egress:
        parameters.append("-GENABLE_HOST_RESULT=1'b1")
        host_definitions.append("-DAIGPU_DXA_PAID_RESULT=1")
    if paid_lease_retire:
        if not result_egress:
            raise ValueError("paid lease retirement needs the original host result")
        parameters.append("-GENABLE_PAID_LEASE_RETIRE=1'b1")
        host_definitions.append("-DAIGPU_DXA_PAID_LEASE_RETIRE=1")
    if paid_source_retire:
        if not paid_lease_retire:
            raise ValueError("paid source retirement needs the original stock lease close")
        parameters.append("-GENABLE_PAID_SOURCE_RETIRE=1'b1")
        host_definitions.append("-DAIGPU_DXA_PAID_SOURCE_RETIRE=1")
    if paid_boot_rearm:
        if not paid_source_retire:
            raise ValueError("paid boot rearm needs the original paid source retirement")
        parameters.append("-GENABLE_PAID_BOOT_REARM=1'b1")
        host_definitions.append("-DAIGPU_DXA_PAID_BOOT_REARM=1")
    if second_stock_lease:
        if not paid_boot_rearm:
            raise ValueError("the second stock lease needs the paid second boot")
        parameters.append("-GENABLE_SECOND_STOCK_LEASE=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_STOCK_LEASE=1")
    if require_import_write_origin:
        parameters.append("-GREQUIRE_IMPORT_WRITE_ORIGIN=1'b1")
    if second_import:
        if not (second_stock_lease and require_import_write_origin and raw_profile==3):
            raise ValueError("second import needs the confirmed stock lease, store origin and selectable codec")
        parameters.append("-GENABLE_SECOND_IMPORT=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_IMPORT=1")
    if second_readback:
        if not second_import:
            raise ValueError("second readback needs the fresh import")
        parameters.append("-GENABLE_SECOND_READBACK=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_READBACK=1")
    if second_compute:
        if not second_readback:
            raise ValueError("second compute needs the paid independent readback")
        parameters.append("-GENABLE_SECOND_COMPUTE=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_COMPUTE=1")
    if second_writeback:
        if not second_compute:
            raise ValueError("second writeback needs paid compute")
        parameters.append("-GENABLE_SECOND_WRITEBACK=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_WRITEBACK=1")
    if second_result_readback:
        if not second_writeback:
            raise ValueError("second result readback needs paid stock writeback")
        parameters.append("-GENABLE_SECOND_RESULT_READBACK=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_RESULT_READBACK=1")
    if second_result_auth:
        if not second_result_readback or second_slot:
            raise ValueError("second result authorization needs a paid result readback and fixed primary first destination")
        parameters.append("-GENABLE_SECOND_RESULT_AUTH=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_RESULT_AUTH=1")
    if second_result_write:
        if not second_result_auth:
            raise ValueError("second result WRITE needs separate paid destination authorization")
        parameters.append("-GENABLE_SECOND_RESULT_WRITE=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_RESULT_WRITE=1")
    if second_result_verify:
        if not second_result_write:
            raise ValueError("second result verification needs the actual paid second guarded WRITE")
        parameters.append("-GENABLE_SECOND_RESULT_VERIFY=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_RESULT_VERIFY=1")
    if second_result_write_close:
        if not second_result_verify:
            raise ValueError("second result write close requires paid read verification and read-window revoke")
        parameters.append("-GENABLE_SECOND_RESULT_WRITE_CLOSE=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_RESULT_WRITE_CLOSE=1")
    if second_host_result:
        if not second_result_write_close:
            raise ValueError("second host result needs the exact paid second guarded WRITE close")
        parameters.append("-GENABLE_SECOND_HOST_RESULT=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_HOST_RESULT=1")
    if second_tmem_lease_retire:
        if not second_host_result:
            raise ValueError("second TMEM lease retirement requires the paid second host result")
        parameters.append("-GENABLE_SECOND_TMEM_LEASE_RETIRE=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_TMEM_LEASE_RETIRE=1")
    if second_source_windows:
        parameters.append("-GENABLE_SECOND_SOURCE_WINDOWS=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_SOURCE_WINDOWS=1")
    if second_read_failure:
        parameters.append("-GENABLE_SECOND_READ_FAILURE=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_READ_FAILURE=1")
    if second_source_error_revoke:
        parameters.append("-GENABLE_SECOND_SOURCE_ERROR_REVOKE=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE=1")
    if second_slot:
        parameters.append("-GENABLE_SECOND_RESULT_SLOT=1'b1")
        host_definitions.append("-DAIGPU_DXA_SECOND_SLOT=1")
    if raw_profile:
        parameters.append("-GRAW_RECORD_PROFILE="+str(raw_profile))
        host_definitions.append("-DAIGPU_DXA_RAW_PROFILE="+str(raw_profile))
    source_evidence=None
    if second_source_windows:
        role=SIM/"dxa_cold_kpair_second_source_evidence.h"
        path=source/role
        if path.resolve(strict=True)!=path or not path.is_file():
            raise ValueError("second-source evidence header must be an exact regular source role")
        source_evidence=(role,h(path))
    argv=[ver,"--cc","--assert","--language","1800-2012","--x-initial","unique","--x-assign","unique",
          "-Wall","-DASSERTIONS","-DSIMULATION","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
          *("-I"+str(x) for x in (config/"hw",rtl,rtl/"libs",rtl/"tmem",rtl/"tcu/v2")),
          vlt,"--Mdir",obj,"--top-module",TOP,*parameters,"--output-split","20000",*ordered]
    raw=run("product-translate",argv,TRANSLATE_LIMIT)
    if re.search(rb"(?im)^\s*%(?:warning|error)",raw):
        raise RuntimeError("unexpected product RTL frontend diagnostics")
    meta=(obj/(MODEL+"__verFiles.dat")).read_text().splitlines()
    observed={}
    invoked=[]
    for line in meta:
        if line.startswith("S "):
            row=shlex.split(line)
            role=Path(row[-1])
            if role in observed or role.resolve(strict=True)!=role or role.stat().st_size!=int(row[1]):
                raise ValueError("unexpected Verilator source record")
            observed[role]=h(role)
        elif line.startswith("C "):
            record=shlex.split(line)
            if len(record)!=2:
                raise ValueError("unexpected Verilator command record")
            # The record is one quoted display string, not a shell command.
            # In particular the apostrophe in an SV-width override is literal.
            invoked.append(record[1])
    tools=(ver.with_name("verilator_bin"),vr/"include/verilated_std.sv",vr/"include/verilated_std_waiver.vlt")
    implicit=(rtl/"VX_scope.vh",rtl/"VX_platform.vh")
    expected={path:digest for path,(_,digest) in zip(ordered,manifest,strict=True)}
    expected.update({role:h(role) for role in (*tools,*implicit,vlt)})
    if observed!=expected or invoked!=[" ".join(map(str,argv[1:]))]:
        raise ValueError("actual product RTL role set or argv changed")
    generated=HOST_ROLES["generated_units"](out,MODEL)
    include=vr/"include"
    cpp_roles = [source / role for role in HOST_ROLES["CPP_UNITS"]]
    compiled=[]
    for cpp in cpp_roles:
        target=out/(cpp.stem+".o")
        run("compile-"+cpp.stem,["/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic",
            *host_definitions,"-I"+str(obj),"-I"+str(source / HOST_ROLES["CLIENT_INCLUDE"]),"-isystem",include,
            "-isystem",include/"vltstd","-c",cpp,"-o",target])
        compiled.append(target)
    fragment=out/"split-no-pch.mk"
    fragment.write_text(prior["FRAGMENT"])
    if h(fragment)!=prior["FRAGMENT_SHA"]:
        raise ValueError("changed linked model recipe")
    archive=obj/(MODEL+"__ALL.a")
    runtime=obj/"libverilated.a"
    run("compile-product-rtl",["/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,runtime.name],COMPILE_LIMIT[resource_profile])
    members={}
    for name,lib in (("model",archive),("runtime",runtime)):
        with lib.open("rb") as stream:
            if stream.read(8)!=b"!<thin>\n":
                raise ValueError("not the required split archive form")
        listed=run(name+"-members",["/usr/bin/ar","t",lib.relative_to(out)]).decode().splitlines()
        if len(set(listed))!=len(listed):
            raise ValueError("duplicate linked object")
        for item in listed:
            o=(out/item).resolve(strict=True)
            if o.parent!=obj or o.suffix!=".o":
                raise ValueError("foreign linked compiler artifact")
            members[item]=h(o.with_suffix(".d"))
    inputs=HOST_ROLES["compiler_inputs"](out,MODEL,members)
    if {k:v for k,v in inputs.items() if k.endswith(".cpp")}!=generated:
        raise ValueError("generated compilation source changed after translation")
    exe=out/"dxa-cold-kpair-sim"
    run("link",["/usr/bin/g++",*compiled,archive,runtime,"-pthread","-lpthread","-latomic","-o",exe])
    with exe.open("rb") as stream:
        if stream.read(4)!=b"\x7fELF":
            raise ValueError("link did not produce an ELF")
    HOST_ROLES["check_compiler_logs"](out,MODEL,ver)
    if HOST_ROLES["compiler_inputs"](out,MODEL,members)!=inputs:
        raise ValueError("compiler inputs changed during link")
    if head!=git(source,"rev-parse","HEAD") or git(source,"status","--porcelain","--untracked-files=all"):
        raise ValueError("source changed while building")
    if any(h(role)!=digest for role,digest in observed.items()):
        raise ValueError("verified RTL source or tool changed while building")
    receipt=dict(source_head=head,write_error_close=write_error_close,result_egress=result_egress,second_slot=second_slot,raw_profile=raw_profile,paid_lease_retire=paid_lease_retire,paid_source_retire=paid_source_retire,paid_boot_rearm=paid_boot_rearm,second_stock_lease=second_stock_lease,manifest_sha256=h(source/SIM/"product-rtl.json"),
                 ordered_rtl=[str(p.relative_to(source)) for p in ordered],
                 actual_opens={str(p):v for p,v in observed.items()},
                 cpp_roles={str(p.relative_to(source)):h(p) for p in cpp_roles},
                 model_members=members,compile_inputs_sha256=inputs,header_sha256=h(obj/(MODEL+".h")),elf_sha256=h(exe),commands=commands)
    if require_import_write_origin:
        receipt["require_import_write_origin"]=True
    if second_import:
        receipt["second_import"]=True
    if second_readback:
        receipt["second_readback"]=True
    if second_compute:
        receipt["second_compute"]=True
    if second_writeback:
        receipt["second_writeback"]=True
    if second_result_readback:
        receipt["second_result_readback"]=True
    if second_result_auth:
        receipt["second_result_auth"]=True
    if second_result_write:
        receipt["second_result_write"]=True
    if second_result_verify:
        receipt["second_result_verify"]=True
        receipt["source_tree"]=git(source,"rev-parse",head+"^{tree}")
    if second_result_write_close:
        receipt["second_result_write_close"]=True
    if second_host_result:
        receipt["second_host_result"]=True
        egress_headers=[SIM/"dxa_cold_kpair_second_host_frame.h",SIM/"dxa_cold_kpair_sim_runner.h"]
        receipt["second_host_egress_headers"]={str(path):h(source/path) for path in egress_headers}
    if second_tmem_lease_retire:
        receipt["second_tmem_lease_retire"]=True
        evidence_header=SIM/"dxa_cold_kpair_second_tmem_evidence.h"
        receipt["second_tmem_evidence_header"]={str(evidence_header):h(source/evidence_header)}
    if source_evidence:
        role,digest=source_evidence
        if h(source/role)!=digest:
            raise ValueError("second-source evidence header changed while building")
        receipt["second_source_windows"]=True
        receipt["second_source_evidence_header"]={str(role):digest}
    receipt["resource_profile"] = resource_profile
    verify_supervisor(source)
    receipt["supervisor_sha256"] = SUPERVISOR_SHA256
    if second_read_failure:
        if h(source/FAILURE_MANIFEST)!=failure_manifest_sha:
            raise ValueError("second-read failure manifest changed while building")
        receipt["second_read_failure"]=True
        receipt["second_read_failure_manifest_sha256"]=failure_manifest_sha
    if second_source_error_revoke:
        receipt["second_source_error_revoke"]=True
    (out/"build-receipt.json").write_text(json.dumps(receipt,indent=2,sort_keys=True)+"\n")
    print(exe)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for role in ("source","configured","output","verilator"):
        p.add_argument("--"+role,type=Path,required=True)
    p.add_argument("--resource-profile", choices=tuple(COMPILE_LIMIT), default="strict",
                   help="serial-extended allows 1350s for split C++ compilation only (default 900s)")
    p.add_argument("--write-error-close",action="store_true",
                   help="compile the optional stock close on a failed output write")
    p.add_argument("--result-egress",action="store_true",help="enable the separately paid raw result packet")
    p.add_argument("--second-slot",action="store_true",help="enable the fixed second destination slot")
    p.add_argument("--second-stock-lease",action="store_true",help="open one verified stock lease after the paid second boot")
    p.add_argument("--paid-boot-rearm",action="store_true",help="verify one more guarded boot after paid source retirement")
    p.add_argument("--paid-source-retire",action="store_true",help="close logical cold source after the original paid lease close")
    p.add_argument("--paid-lease-retire",action="store_true",help="pay the stock lease close after the original result")
    p.add_argument("--require-import-write-origin",action="store_true",
                   help="qualify guarded import with the real stock store origin sideband")
    p.add_argument("--second-import",action="store_true",help="enable one second guarded import")
    p.add_argument("--second-readback",action="store_true",help="read the second imported tensor rows")
    p.add_argument("--second-compute",action="store_true",help="enable one second stock-operand tile computation")
    p.add_argument("--second-writeback",action="store_true",help="enable second result writeback into stock TMEM")
    p.add_argument("--second-result-readback",action="store_true",help="read the paid second result row from stock TMEM")
    p.add_argument("--second-result-auth",action="store_true",help="authorize a bounded second stock result destination")
    p.add_argument("--second-result-write",action="store_true",help="issue one distinct guarded second result beat")
    p.add_argument("--second-result-verify",action="store_true",help="verify and revoke one second guarded read-only result window")
    p.add_argument("--second-result-write-close",action="store_true",help="retire the distinct second stock WRITE-only window")
    p.add_argument("--second-host-result",action="store_true",help="enable separate second host packet after the native write revoke")
    p.add_argument("--second-tmem-lease-retire",action="store_true",help="enable observed second DEALLOC and independently verified empty QUERY")
    p.add_argument("--second-source-windows",action="store_true",help="enable paired read-only second-source windows and verify their later raw revocation")
    p.add_argument("--second-read-failure",action="store_true",help="enable the held diagnostic for a failed second destination read")
    p.add_argument("--second-source-error-revoke",action="store_true",
                   help="allow paired source disables after a paid second-read failure")
    p.add_argument("--raw-profile",type=int,choices=(0,1,2,3),default=0,help="1=raw LZ4, 2=raw Snappy, 3=selectable gzip/LZ4/Snappy")
    a=p.parse_args()
    roles=(a.source,a.configured,a.output,a.verilator)
    build(*(role.resolve(strict=True) for role in roles),a.write_error_close,a.result_egress,a.second_slot,a.raw_profile,a.paid_lease_retire,a.paid_source_retire,a.paid_boot_rearm,a.second_stock_lease,a.require_import_write_origin,a.second_import,a.second_readback,a.second_compute,a.second_writeback,a.second_result_readback,a.second_result_auth,a.second_result_write,a.second_result_verify,a.second_result_write_close,a.second_host_result,a.second_tmem_lease_retire,a.second_source_windows,second_read_failure=a.second_read_failure,
          second_source_error_revoke=a.second_source_error_revoke,resource_profile=a.resource_profile)


if __name__=="__main__":
    main()
