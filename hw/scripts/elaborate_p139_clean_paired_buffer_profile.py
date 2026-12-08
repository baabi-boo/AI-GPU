#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Elaborate the optional production P2 root without importing a testbench."""

from argparse import ArgumentParser
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

PROFILE = "clean-paired-buffered"
TOP = "VX_p2_clean_paired_buffer_guarded_rs_soc_top"
TOP_SHA = "e185cf01fea823ac03506f78ad17955b197667a0bce61600fe770cc142ff309a"
VERSION = "Verilator 5.050 2026-07-01 rev v5.050"
LIMIT = 384 * (1 << 20)
SAFE = re.compile(r"[a-zA-Z0-9_./-]+")
PORTS = ("core_req", "core_req_ready", "core_rsp", "core_rsp_ready", "media_format_valid",
         "slice_parked", "directory_init_done", "phy_cmd_valid", "phy_cpl_valid")
ASSEMBLER_SHA = "91c6c24895facf76c87a9e383d1efdf5dcf3e87d06d79b15cc101e634eddc9a7"
ADVISORY_DIGESTS = {
    "a605365e73ef6d9a648e2d995f2648be0849aece9fafa8c458ffda24f7733d76",
    "a1115cb528088c91c2e0dd5699e78c2175bd29c525c30f97af2c341ac9e11773",
    "e9e9afbc933bfc7e17f7915397d778072d3845d94149ec9c922786fad4af42a5",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)

def canonical(path, directory=False):
    p = Path(path)
    require(p.is_absolute() and SAFE.fullmatch(str(p)) and p.resolve(strict=True) == p,
            f"noncanonical path: {p}")
    require(p.is_dir() if directory else p.is_file(), f"wrong path type: {p}")
    return p

def hashes(data):
    return sha256(data).hexdigest(), sha1(f"blob {len(data)}\0".encode() + data).hexdigest()

def freeze(manifest, source, build, bundle):
    m = json.loads(manifest.read_text())
    require((m["schema_version"], m["profile"], m["top"]) == (1, PROFILE, TOP)
            and (m["source_root"], m["build_root"], m["bundle_root"]) == tuple(map(str,(source,build,bundle))),
            "wrong bound production profile, top, or roots")
    groups = (m["sources"],m["implicit_sources"])
    require(tuple(map(len,groups))==(71,14), "unexpected ordered RTL closure")
    by_path = {}
    role_names = set()
    top_path = bundle/"rtl"/(TOP+".sv")
    for group in groups:
        for row in group:
            f = canonical(row["path"])
            role = row["role"]
            kind = row["kind"]
            roots = {"tracked":source,"derived":bundle,"configured":build}
            require(kind in roots and row["license"]=="Apache-2.0"
                    and f.is_relative_to(roots[kind]) and f.relative_to(roots[kind]).as_posix()==role,
                    f"unbound production role: {role}")
            allowed = (f.is_relative_to(source/"hw/rtl") if kind=="tracked" else
                       f.is_relative_to(bundle/"rtl") if kind=="derived" else
                       role in ("hw/VX_config.vh","hw/VX_types.vh"))
            require(allowed and not f.name.startswith("tb_") and "fault" not in f.stem
                    and f not in by_path and role not in role_names and f.suffix in (".sv",".vh"),
                    f"non-production or repeated role: {role}")
            require(hashes(f.read_bytes())==(row["sha256"],row["git_blob"]), f"changed role: {role}")
            by_path[f]=row["sha256"]
            role_names.add(role)
    require(sum(r["kind"]=="derived" for r in groups[0]) == 12 and by_path[top_path]==TOP_SHA
            and canonical(groups[0][-1]["path"])==top_path, "wrong new root or derived closure")
    expected_includes=[f"+incdir+{v}" for v in
                       (build/"hw",source/"hw/rtl",source/"hw/rtl/libs",source/"hw/rtl/coherence/dir")]
    expected_defines=["+define+SIMULATION","+define+ASSERTIONS"]
    require(m["includes"]==expected_includes and m["defines"]==expected_defines,"wrong elaboration flags")
    lists={"sources.f":[r["path"] for r in groups[0]],"includes.f":expected_includes,"defines.f":expected_defines}
    require(set(m["filelists"])==set(lists), "wrong file-list roles")
    for k,lines in lists.items():
        f=canonical(m["filelists"][k]["path"])
        data=f.read_bytes()
        require(f==bundle/k and data==("\n".join(lines)+"\n").encode("ascii")
                and hashes(data)[0]==m["filelists"][k]["sha256"],f"unbound filelist: {k}")
        by_path[f]=hashes(data)[0]
    by_path[manifest]=hashes(manifest.read_bytes())[0]
    return m, by_path

def bind_assembler(source, build, bundle, manifest_pin):
    assembler = canonical(source/"hw/scripts/assemble_p139_clean_paired_buffer_profile.py")
    require(hashes(assembler.read_bytes())[0] == ASSEMBLER_SHA, "wrong pinned production assembler")
    command = [sys.executable,"-I","-S","-B",str(assembler),
               "--source-root",str(source),"--build-root",str(build),"--out-dir",str(bundle),"--check"]
    result = subprocess.run(command,check=True,timeout=45,capture_output=True,text=True)
    require(not result.stderr,"unexpected assembly verification diagnostic")
    exact = json.loads(result.stdout)
    require(exact=={"bundle_root":str(bundle),"manifest_sha256":manifest_pin,"profile":PROFILE,
                    "top":TOP,"explicit_sources":71,"implicit_sources":14,"derived_sources":12},
            "assembly verification receipt did not match the bound product profile")
    return assembler,exact

def artifact_bytes(root):
    size=0
    for f in root.rglob("*"):
        try:
            if f.is_file():
                size+=f.stat().st_size
        except FileNotFoundError:
            # The frontend can atomically rename a temporary output.
            continue
    return size

def measure(cmd, output, env):
    minimum=shutil.disk_usage(output).free
    require(minimum>=1<<30,"the hardware build needs at least 1 GiB free")
    peak=0
    deadline=time.monotonic()+150
    with (output/"verilator.log").open("xb") as log:
        process=subprocess.Popen(cmd,cwd=output,stdout=log,stderr=subprocess.STDOUT,env=env,
                                 start_new_session=True)
        try:
            while True:
                minimum=min(minimum,shutil.disk_usage(output).free)
                peak=max(peak,artifact_bytes(output))
                require(minimum>=512*(1<<20) and peak<=LIMIT and time.monotonic()<deadline,
                        "configured product elaboration exceeded its resource budget")
                code=process.poll()
                if code is not None:
                    break
                time.sleep(0.25)
        finally:
            if process.poll() is None:
                os.killpg(process.pid,signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL)
                    process.wait()
    require(code==0,f"Verilator exited {code}; see verilator.log")
    return minimum,peak

def warnings(output, source):
    blocks=[]
    for line in (output/"verilator.log").read_text().replace(str(source),"{SOURCE}").splitlines():
        if line.startswith("%Error"):
            raise ValueError(line)
        if line.startswith("%Warning-"):
            blocks.append([line])
        elif line.startswith("- V e r") or line.startswith("- Verilator:"):
            break
        elif blocks:
            blocks[-1].append(line)
    seen={hashes(("\n".join(lines)+"\n").encode())[0] for lines in blocks}
    require(len(blocks)==3 and seen==ADVISORY_DIGESTS,"unexpected product elaboration diagnostics")
    return sorted(seen)

def main():
    cli=ArgumentParser(allow_abbrev=False,description=__doc__)
    for flag in ("source-root","build-root","bundle","out-dir"):
        cli.add_argument("--"+flag,type=Path,required=True)
    cli.add_argument("--verilator",default="verilator")
    a=cli.parse_args()
    try:
        source,build,bundle=(canonical(f,True) for f in (a.source_root,a.build_root,a.bundle))
        require(not build.is_relative_to(source) and bundle.is_relative_to(build)
                and bundle!=build,"select a bound out-of-tree bundle")
        out=a.out_dir
        require(out.is_absolute() and out.parent.resolve(strict=True)==out.parent and out.parent==bundle.parent
                and SAFE.fullmatch(str(out)) and not out.exists(),"select a fresh sibling evidence directory")
        manifest=canonical(bundle/"manifest.json")
        m,pins=freeze(manifest,source,build,bundle)
        assembler,assembly_receipt=bind_assembler(source,build,bundle,pins[manifest])
        pins[assembler]=ASSEMBLER_SHA
        executable=shutil.which(a.verilator)
        require(executable is not None,"Verilator 5.050 is unavailable")
        v=canonical(Path(executable).resolve(strict=True))
        root=canonical(Path(os.environ.get("VERILATOR_ROOT",str(v.parent.parent/"share/verilator"))).resolve(),True)
        env=dict(os.environ,LC_ALL="C",VERILATOR_ROOT=str(root))
        version=subprocess.run([str(v),"--version"],check=True,timeout=10,env=env,capture_output=True,text=True).stdout.strip()
        require(version==VERSION,"the selected product profile requires exact Verilator 5.050")
        tool_sources={canonical(v.parent/"verilator_bin"),
                      canonical(root/"include/verilated_std.sv"),
                      canonical(root/"include/verilated_std_waiver.vlt")}
        pins.update({f:hashes(f.read_bytes())[0] for f in tool_sources | {v}})
        out.mkdir()
        obj=out/"obj"
        cmd=[str(v),"--cc","--output-split","20000","--language","1800-2012","--assert","-Wall","-Wno-fatal",
             "--top-module",TOP,"--Mdir",str(obj),*m["includes"],*m["defines"],
             "-y",str(source/"hw/rtl/libs"),"-y",str(source/"hw/rtl/coherence/dir"),
             *[row["path"] for row in m["sources"]]]
        (out/"argv.json").write_text(json.dumps(cmd,indent=2)+"\n")
        (out/"assembly-checked.json").write_text(json.dumps(assembly_receipt,sort_keys=True,indent=2)+"\n")
        minimum,peak=measure(cmd,out,env)
        allowed=warnings(out,source)
        header=canonical(obj/("V"+TOP+".h"))
        ledger=canonical(obj/("V"+TOP+"__verFiles.dat"))
        ft=ledger.read_text().splitlines()
        srows=[canonical(shlex.split(line)[-1]) for line in ft if line.startswith("S ")]
        expected={Path(r["path"]) for r in (m["sources"]+m["implicit_sources"])}|tool_sources
        require(len(srows)==len(expected)==88 and set(srows)==expected,
                "actual Verilator input closure differed from the production manifest")
        require(all(re.search(r"\b"+re.escape(port)+r"\b",header.read_text()) for port in PORTS),
                "unexpected generated production root port contract")
        require(all(hashes(f.read_bytes())[0]==h for f,h in pins.items()),"a bound source or tool changed during elaboration")
        report={"outcome":"pass","scope":"asserted production RTL elaboration, not synthesis or hardware qualification",
                "profile":PROFILE,"top":TOP,"verilator":version,
                "manifest_sha256":pins[manifest],"generated_header_sha256":hashes(header.read_bytes())[0],
                "actual_frontend_manifest_sha256":hashes(ledger.read_bytes())[0],
                "explicit_sources":71,"implicit_sources":14,"tool_reads":3,"actual_reads":88,
                "actual_opened_sha256":{str(f):pins[f] for f in sorted(expected)},
                "inherited_advisory_block_sha256":allowed,"minimum_free_bytes":minimum,"peak_build_bytes":peak}
        (out/"elaboration.json").write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
    except (KeyError,IndexError,TypeError,ValueError,OSError,subprocess.SubprocessError) as exc:
        print(f"P2 product elaboration failed: {exc}",file=sys.stderr)
        return 1
    print(f"Production P2 RTL elaboration PASS: {TOP}, 71 explicit / 88 actual reads")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
