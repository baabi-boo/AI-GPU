#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Plan (default) or explicitly capture one opt-in ordinary fabric run. Not a trace validator."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "fabric_ordinary_inputs.json"
MANIFEST_SHA = "bed0ac9252b1344a506fbce6dc9c6b77b1386ae998a3b41ca3b1c697167ac5b7"
ORDER_SHA = "169e253c6271d99919a864cd3663b72262727c458d151aaff69ecd243621d0f6"
TOP = "VX_p2_coherent_soc_top"
STEM = "V" + TOP
SIM = "hw/dv/noc_coherence/sim"
TAGS = ("frontend", "build", "ordinary")
CAPS = dict(zip(TAGS, (120, 240, 60), strict=True))
TRACE_LIMITS = {"raw-v2.jsonl": 128 * 2**20, "markers.jsonl": 8192, "prelude-v1.jsonl": 2**20}
PATH_ENV = "/usr/bin:/bin"
ABS = re.compile(r"(?:/[A-Za-z0-9_.-]+)+\Z")
HOST_ABS = re.compile(r"(?:/[A-Za-z0-9_.+-]+)+\Z")
REL = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")


def need(ok, why):
    if not ok:
        raise ValueError(why)


def no_dots(s):
    return not ({".", ".."} & set(s.split("/")))


def safe_abs(value, *, host=False):
    s = os.fspath(value)
    need(isinstance(s, str) and (HOST_ABS if host else ABS).fullmatch(s) and no_dots(s), f"not an absolute Make-safe canonical path: {s!r}")
    return Path(s)


def safe_rel(s):
    need(isinstance(s, str) and REL.fullmatch(s) and no_dots(s), f"invalid relative manifest path: {s!r}")
    return s


def directory(path):
    p = safe_abs(path)
    need(p.is_dir() and p.resolve(strict=True) == p, f"directory missing or symlinked: {p}")
    return p


def regular(path, unique=False, executable=False, *, host=False):
    p = safe_abs(path, host=host)
    need(p.is_file() and p.resolve(strict=True) == p, f"file missing or symlinked: {p}")
    st = p.stat()
    need(not unique or st.st_nlink == 1, f"aliased output file: {p}")
    need(not executable or os.access(p, os.X_OK), f"executable missing execute access: {p}")
    return p


def hash_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def fact(p, unique=False, *, host=False):
    p = regular(p, unique=unique, host=host)
    with p.open("rb") as f:
        return {"bytes": os.fstat(f.fileno()).st_size, "sha256": hashlib.file_digest(f, "sha256").hexdigest()}


def exact(p, expected, unique=False, *, host=False):
    got = fact(p, unique=unique, host=host)
    need(got == expected, f"pinned input changed: {p}")
    return got


def check_fact(d):
    need(set(d) == {"bytes", "sha256"} and type(d["bytes"]) is int and d["bytes"] > 0 and HEX.fullmatch(d["sha256"]),
         "invalid manifest fingerprint")
    return d


def unique_json_pairs(pairs):
    x = dict(pairs)
    need(len(x) == len(pairs), "duplicate manifest or generated JSON field")
    return x


def read_manifest():
    raw = regular(MANIFEST).read_bytes()
    need(hash_bytes(raw) == MANIFEST_SHA, "ordinary source manifest changed; review a new pinned revision")
    m = json.loads(raw, object_pairs_hook=unique_json_pairs)
    order = m["rtl_order"]
    need(m["schema"] == 1 and m["top"] == TOP and m["phase_caps_s"] == CAPS
         and m["min_start_bytes"] == 2 * 1024**3 and m["min_phase_bytes"] == 512 * 2**20
         and len(order) == len(set(order)) == 100
         and hash_bytes(("\n".join(order) + "\n").encode()) == ORDER_SHA, "unexpected top, order, or phase bounds")
    for r in m["sources"]:
        for key in ("origin", "stage"):
            safe_rel(r[key])
        check_fact({k:r[k] for k in ("bytes", "sha256")})
    for q in m["include_dirs"] + m["verilator_sources"] + list(m["vendor_files"]):
        safe_rel(q)
    for v in m["cpp_dependencies"].values():
        for q in v:
            safe_rel(q)
    roles = Counter(r["role"] for r in m["sources"])
    need(len(m["sources"]) == len({r["stage"] for r in m["sources"]}) == 130
         and sum(r["bytes"] for r in m["sources"]) == 2086828
         and roles == {"explicit_rtl":100,"implicit_rtl":13,"tracked_header":2,"vlt":1,
                       "unchanged_host_golden":2,"explicit_config_header":3,"ordinary_cpp":1,"ordinary_header":8}
         and len(m["verilator_sources"]) == len(set(m["verilator_sources"])) == 119
         and {r["stage"] for r in m["sources"] if r["role"] == "explicit_rtl"} == {"repo/"+q for q in order},
         "unexpected sparse input/closure count")
    return m


def out_path(value, protected):
    p = safe_abs(value)
    need(not any(p.is_relative_to(q) for q in protected), "output must be outside repository, config, and tools")
    directory(p.parent)
    need(not os.path.lexists(p), "fresh output must not exist, including broken symlinks")
    need(os.access(p.parent, os.W_OK | os.X_OK), "output parent not writable/searchable")
    return p


def expand(name, roots):
    tag, slash, tail = name.partition("/")
    need(slash and tag in roots, f"unbound path label: {name}")
    return roots[tag] / safe_rel(tail)


def shape(out, ver, make, m):
    repo, cfg, component, objs = (out/n for n in ("repo","config","component","obj"))
    gold = repo/SIM/"p2_golden_ref.cpp"
    exe = out/"sim_ordinary"
    args = [
        str(ver),"--cc","--exe","-j","1","--assert","-DASSERTIONS","-DSIMULATION","-Wno-DECLFILENAME","-Wno-REDEFMACRO",
        "--x-initial","unique","--x-assign","unique","--output-split","5000","--output-split-cfuncs","500",
        "-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64","-y",str(repo/"hw/rtl/libs"),"-GMESH_X=2","-GMESH_Y=2","-GNUM_SLICES=4",
        "-I"+str(cfg),*("-I"+str(repo/p) for p in m["include_dirs"]),
        "--Mdir",str(objs),"-o",str(exe),"-CFLAGS",f"-std=c++20 -O0 -I{gold.parent} -I{component}",
        str(repo/"hw/unittest/verilator.vlt.in"),"--top-module",TOP,
        *(str(repo/q) for q in m["rtl_order"]),str(gold),str(component/"tb_clean_native.cpp"),
    ]
    return {
        "frontend":{"argv":args,"cwd":str(repo),"timeout_s":CAPS["frontend"]},
        "build":{"argv":[str(make),"-C",str(objs),"-j1","-f",STEM+".mk"],"cwd":str(objs),"timeout_s":CAPS["build"]},
        "ordinary":{"argv":[str(exe)],"cwd":str(out/"trace"),"timeout_s":CAPS["ordinary"]},
    }


def bind_declared_kit(launcher, kit):
    expected = directory(launcher.parent.parent / "share" / "verilator")
    need(kit == expected, "declared kit must be the launcher’s adjacent canonical kit")


def build_plan(repo, config_dir, out_dir, verilator, verilator_root, make):
    repo, cfg, kit = map(directory,(repo, config_dir, verilator_root))
    ver = regular(verilator, executable=True)
    make = regular(make, executable=True)
    need(ver.name == "verilator" and make.name == "make", "supply direct canonical verilator and make executables")
    bind_declared_kit(ver, kit)
    out = out_path(out_dir, (HERE.parents[3],repo,cfg,kit,ver.parent,make.parent))
    m = read_manifest()
    inputs = []
    for s in m["sources"]:
        path=expand(s["origin"],{"repo":repo,"config":cfg})
        expected={k:s[k] for k in ("bytes","sha256")}
        inputs.append({"source":str(path),"stage":s["stage"],**exact(path,expected)})
    vendor = {}
    vendor_bin = ver.parent / "verilator_bin"
    regular(vendor_bin, executable=True)
    for alias, expected in m["vendor_files"].items():
        p=expand(alias,{"tool":ver.parent,"kit":kit})
        vendor[str(p)]=exact(p,check_fact(expected))
    need(str(ver) in vendor and str(vendor_bin) in vendor, "frontend launcher or backend not in verified kit")
    host = {}
    path_resolutions = {}
    for n, expected in m["toolchain_path_tools"].items():
        found=shutil.which(n,path=PATH_ENV)
        need(found, f"host tool missing from clean PATH: {n}")
        resolved=Path(found).resolve(strict=True)
        path_resolutions[n]=str(resolved)
        regular(resolved,executable=True,host=True)
        host[str(resolved)]=exact(resolved,check_fact(expected),host=True)
    host[str(make)]=exact(make,check_fact(m["make"]))
    alias_roots={"tool":ver.parent,"kit":kit,"out":out}
    stage_facts={str(out/r["stage"]):{k:r[k] for k in ("bytes","sha256")} for r in inputs}
    deps={str(q):(stage_facts|vendor)[str(q)] for q in (expand(x,alias_roots) for x in m["verilator_sources"])}
    return {
        "schema":1,"scope":"one opt-in ordinary directed RTL capture, not a validated verdict",
        "manifest_sha256":MANIFEST_SHA,"policy_sha256":m["ordinary_policy_sha256"],"top":TOP,
        "out":str(out),"kit":str(kit),"backend":str(vendor_bin),"minimum_start_free_bytes":m["min_start_bytes"],
        "minimum_phase_free_bytes":m["min_phase_bytes"],"source_inputs":inputs,
        "empty_include_dirs":[str(out/"repo"/q) for q in m["include_dirs"]],
        "read_only_tool_fingerprints":vendor|host,"host_path_resolutions":path_resolutions,"expected_frontend_inputs":deps,
        "expected_cpp_dependencies":{k:sorted(str(expand(x,alias_roots)) for x in vals)
                                     for k,vals in m["cpp_dependencies"].items()},
        "stages":shape(out,ver,make,m),"environment":{"PATH":PATH_ENV,"LC_ALL":"C","LANG":"C","OBJCACHE":"",
                                                     "HOME":str(out/"home"),"TMPDIR":str(out/"tmp"),
                                                     "VERILATOR_ROOT":str(kit)},
    }


def canonical(data):
    return json.dumps(data, sort_keys=True, indent=2) + "\n"


def write_once(path,data):
    with path.open("x",encoding="utf-8") as f:
        text=canonical(data)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    return hash_bytes(text.encode())


def private_dir(p):
    p = directory(p)
    st=p.stat()
    need(st.st_uid==os.getuid() and not st.st_mode&0o077, f"not a private directory: {p}")
    return p


def make_dir(out,p):
    need(p.is_relative_to(out), "directory outside fresh run")
    for q in reversed([q for q in (p,*p.parents) if q.is_relative_to(out) and q!=out]):
        if not os.path.lexists(q):
            q.mkdir(mode=0o700)
        private_dir(q)


def verify_installed(plan):
    out=Path(plan["out"])
    claimed={out/r["stage"] for r in plan["source_inputs"]}
    actual=set()
    for root in (out/"repo",out/"config",out/"component"):
        for p,ds,fs in os.walk(private_dir(root),followlinks=False):
            p=Path(p)
            for n in ds: private_dir(p/n)
            for n in fs: actual.add(regular(p/n,unique=True))
    need(actual==claimed,"staged source inventory differs")
    for r in plan["source_inputs"]:
        exact(out/r["stage"],{k:r[k] for k in ("bytes","sha256")},unique=True)
    for name,p in plan["host_path_resolutions"].items():
        found=shutil.which(name,path=PATH_ENV)
        need(found and Path(found).resolve(strict=True)==Path(p),"clean PATH tool resolution changed: "+name)
        regular(p,executable=True,host=True)
    for p in (plan["backend"], plan["stages"]["frontend"]["argv"][0], plan["stages"]["build"]["argv"][0]):
        regular(p,executable=True)
    host_targets=set(plan["host_path_resolutions"].values())
    for name,pin in plan["read_only_tool_fingerprints"].items():
        exact(name,pin,host=name in host_targets)


def install(plan):
    out=Path(plan["out"])
    need(shutil.disk_usage(out.parent).free>=plan["minimum_start_free_bytes"], "less than 2 GiB free; native run not admitted")
    out.mkdir(mode=0o700,exist_ok=False)
    for r in plan["source_inputs"]:
        dest=out/r["stage"]
        make_dir(out,dest.parent)
        raw=regular(r["source"]).read_bytes()
        need(len(raw)==r["bytes"] and hash_bytes(raw)==r["sha256"],"source changed while installing")
        with dest.open("xb") as f:
            f.write(raw)
    for p in [Path(q) for q in plan["empty_include_dirs"]]+[out/x for x in ("obj","trace","home","tmp","phases")]:
        make_dir(out,p)
    verify_installed(plan)
    need(shutil.disk_usage(out).free>=plan["minimum_start_free_bytes"],
         "less than 2 GiB free after sparse install; frontend not admitted")
    return out


def phase(plan, run_id, tag):
    out=Path(plan["out"])
    need(tag in TAGS and shutil.disk_usage(out).free>=plan["minimum_phase_free_bytes"],"phase/disk admission failed")
    scratch=private_dir(out/"phases")/tag
    scratch.mkdir(mode=0o700,exist_ok=False)
    info=plan["stages"][tag]
    write_once(scratch/"command.json",{"run_id":run_id,"phase":tag,**info,"environment":plan["environment"],"shell":False})
    deadline=time.monotonic()+info["timeout_s"]
    started=time.time_ns()
    timed_out=False
    interrupted=None
    rc=None
    # Keep zero-length stderr as actual output, not invented stdout/exit.
    time.sleep(.012)
    with (scratch/"stdout.log").open("xb") as outlog,(scratch/"stderr.log").open("xb") as errlog:
        try:
            proc=subprocess.Popen(info["argv"],cwd=info["cwd"],env=plan["environment"],shell=False,start_new_session=True,
                                  stdin=subprocess.DEVNULL,stdout=outlog,stderr=errlog)
        except OSError as e:
            interrupted=e
        else:
            try:
                rc=proc.wait(timeout=max(0,deadline-time.monotonic()))
            except BaseException as e:
                try: os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError: pass
                rc=proc.wait()
                timed_out=isinstance(e,subprocess.TimeoutExpired)
                if not timed_out:
                    interrupted=e
    result={"run_id":run_id,"phase":tag,"returncode":rc,"timed_out":timed_out,
            "started_ns":started,"finished_ns":time.time_ns()}
    if interrupted is not None:
        result["interrupted"]=True
    write_once(scratch/"process.json",result)
    if interrupted is not None:
        raise interrupted
    need(rc==0 and not timed_out and 0<result["finished_ns"]-started<=info["timeout_s"]*10**9,
         f"{tag} failed or exceeded its fixed bound; logs retained, no retry")
    return result


def created(p,result):
    p=regular(p,unique=True)
    st=p.stat()
    need(st.st_uid==os.getuid() and not st.st_mode&0o077 and
         result["started_ns"]<=st.st_mtime_ns<=result["finished_ns"] and result["started_ns"]<=st.st_ctime_ns,
         f"not a fresh private phase output: {p}")
    return p


def make_var(text, key):
    s=re.sub(r"\\[ \t]*\n"," ",text)
    values=re.findall(r"^"+key+r"[ \t]*=[ \t]*(.*)$",s,re.M)
    need(len(values)==1,"generated Make variable missing/duplicated: "+key)
    return values[0].split()


def verify_frontend(plan,result):
    out=Path(plan["out"])
    obj=private_dir(out/"obj")
    data=created(obj/(STEM+"__verFiles.dat"),result)
    need(data.stat().st_size<=2**20,"unexpectedly large Verilator input record")
    entries=[shlex.split(x) for x in data.read_text().splitlines() if x.startswith("S ")]
    need(len(entries)==119 and all(len(x)==9 and x[1].isdigit() for x in entries),"wrong native dependency record shape")
    observed={x[-1]:int(x[1]) for x in entries}
    need(len(observed)==119 and observed=={k:v["bytes"] for k,v in plan["expected_frontend_inputs"].items()},
         "native source closure differs; no fallback to checkout or older stage")
    for p,pin in plan["expected_frontend_inputs"].items():
        exact(p,pin)
    mk=created(obj/(STEM+".mk"),result)
    text=mk.read_text()
    expected_exe=plan["stages"]["ordinary"]["argv"][0]
    front=plan["stages"]["frontend"]["argv"]
    cpp=front[-2:]
    dirs={(obj/s).resolve(strict=True) for s in make_var(text,"VM_USER_DIR")}
    classes=make_var(text,"VM_USER_CLASSES")
    need(re.findall(r"^default: (\S+)$",text,re.M)==[expected_exe]
         and len(classes)==2 and set(classes)=={"p2_golden_ref","tb_clean_native"}
         and dirs=={out/"repo",Path(cpp[0]).parent,out/"component"}
         and make_var(text,"VERILATOR_ROOT")==[plan["kit"]]
         and make_var(text,"VM_USER_CFLAGS")==front[front.index("-CFLAGS")+1].split()
         and re.findall(r"^include (.+)$",text,re.M)==[STEM+"_classes.mk","$(VERILATOR_ROOT)/include/verilated.mk"]
         and all(re.findall(r"^"+Path(q).stem+r"\.o: *(\S+) *$",text,re.M)==[q] for q in cpp),
         "unreviewed generated Make runtime, host classes, or output path")
    saved=(data,mk,created(obj/(STEM+"_classes.mk"),result),created(obj/(STEM+".h"),result))
    return {p.name:fact(p,unique=True) for p in saved}


def verify_build(plan,result):
    out=Path(plan["out"])
    obj=private_dir(out/"obj")
    inputs={}
    for n, expected in plan["expected_cpp_dependencies"].items():
        p=created(obj/n,result)
        target, sep, dep=p.read_text().partition(":")
        paths=dep.replace("\\\n"," ").split()
        need(sep and "\n" not in target and target.endswith(".o") and len(paths)==len(set(paths)),
             "bad generated C++ dependency record: "+n)
        paths=[Path(os.path.normpath(obj/q)) for q in paths]
        got=sorted(str(regular(q)) for q in paths)
        need(got==expected,"C++ include/source closure differs: "+n)
        inputs[n]=fact(p,unique=True)
    binary=created(regular(out/"sim_ordinary",unique=True,executable=True),result)
    pin=fact(binary,unique=True)
    need(pin["bytes"]>0,"fresh binary empty")
    return {"cpp_dependencies":inputs,"binary":pin}


def capture_trace(plan,result):
    out=Path(plan["out"])
    trace=private_dir(out/"trace")
    need({p.name for p in trace.iterdir()}==set(TRACE_LIMITS),"unexpected ordinary trace artifact set")
    logs={n:fact(created(trace/n,result),unique=True) for n in TRACE_LIMITS}
    need(all(0<v["bytes"]<=TRACE_LIMITS[n] for n,v in logs.items()),"missing, empty or oversized trace file")
    phase_dir=private_dir(out/"phases/ordinary")
    final=created(phase_dir/"stdout.log",result).read_text()
    need(created(phase_dir/"stderr.log",result).stat().st_size==0
         and len(re.findall(r"^CLEAN_NATIVE_TRACE_COMPLETE measured_edges=[1-9][0-9]*$",final,re.M))==1
         and not re.search(r"%Error|\$error|Assertion failed|CLEAN_NATIVE_TRACE_INCOMPLETE|CHECKS_PASSED",final,re.I),
         "not a complete ordinary capture")
    return logs


def execute(plan):
    out=install(plan)
    run_id=secrets.token_hex(32)
    plan_sha=write_once(out/"plan.json",plan)
    receipts={}
    for tag in TAGS:
        verify_installed(plan)
        role={"frontend":"obj","build":"sim_ordinary","ordinary":"trace"}[tag]
        p=out/role
        need((not os.path.lexists(p)) if tag=="build" else not any(private_dir(p).iterdir()),
             "phase output already exists")
        if tag in ("build", "ordinary"):
            need(verify_frontend(plan,receipts["frontend"])==front,"frontend output changed before phase")
        if tag=="ordinary":
            need(verify_build(plan,receipts["build"])==build,"binary or build inputs changed before runtime")
        receipts[tag]=phase(plan,run_id,tag)
        if tag=="frontend":
            front=verify_frontend(plan,receipts[tag])
        elif tag=="build":
            build=verify_build(plan,receipts[tag])
    verify_installed(plan)
    need(verify_frontend(plan,receipts["frontend"])==front and verify_build(plan,receipts["build"])==build,
         "frontend/build evidence drifted during capture")
    trace_artifacts=capture_trace(plan,receipts["ordinary"])
    phase_files={tag:{n:fact(out/"phases"/tag/n,unique=True) for n in ("command.json","process.json","stdout.log","stderr.log")}
                 for tag in TAGS}
    capture={"schema":1,"status":"captured_unvalidated","run_id":run_id,"plan_sha256":plan_sha,
             "policy_sha256":plan["policy_sha256"],"frontend":front,"build":build,"phases":receipts,
             "phase_artifacts":phase_files,"trace_artifacts":trace_artifacts}
    return {"capture":str(out/"capture.json"),"capture_sha256":write_once(out/"capture.json",capture),
            "status":"captured_unvalidated"}


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    mode=ap.add_mutually_exclusive_group()
    mode.add_argument("--plan-only",action="store_true",help="default; do not create anything or execute a tool")
    mode.add_argument("--run",action="store_true",help="explicitly capture one fresh attempt")
    ap.add_argument("--repo",default=str(HERE.parents[3]))
    for n in ("config-dir","out-dir","verilator","verilator-root","make"):
        ap.add_argument("--"+n,required=True)
    args=ap.parse_args(argv)
    try:
        prospective=build_plan(args.repo,args.config_dir,args.out_dir,args.verilator,args.verilator_root,args.make)
        if args.run:
            old=os.umask(0o077)
            try: result=execute(prospective)
            finally: os.umask(old)
        else:
            result={"status":"cold_plan_only","native_invocations":0,"will_create_output":False,**prospective}
    except (OSError,ValueError,IndexError,KeyError,TypeError,RuntimeError) as e:
        ap.exit(1,f"ordinary capture stopped: {e}\n")
    print(canonical(result),end="")


if __name__=="__main__":
    main(sys.argv[1:])
