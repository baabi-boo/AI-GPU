#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the bounded P185 leaf proof independently of the mounted path."""
import argparse
from hashlib import file_digest,sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

RTL=Path("hw/rtl/dxa/v2")
DV=Path("hw/dv/hbm_de")
PACKAGES=(Path("hw/rtl/tmem/VX_tmem_pkg.sv"),RTL/"VX_dxa_v2_tmem_shared_ports_pkg.sv")
CASES=(
    ("permit","VX_dxa_v2_lmem64_compute_permit","tb_p185_lmem64_compute_permit",
     b"P185_LMEM64_COMPUTE_PERMIT_PASS checks=38 cases=7",False),
    ("lease","VX_dxa_v2_lmem64_lsu_lease","tb_p185_lmem64_lsu_lease",
     b"P185_LMEM64_LSU_LEASE_PASS checks=18 cases=4",False),
    ("snapshot","VX_dxa_v2_cta_lmem64_snapshot_owner","tb_p185_cta_lmem64_snapshot_owner",
     b"P185_CTA_LMEM64_SNAPSHOT_OWNER_PASS checks=107 cases=6 rows=8 replies=7 results=4",False),
    ("store","VX_dxa_v2_lmem64_tmem_store_owner","p185_store_unit",
     b"PASS P185 isolated typed store: 20858 checks across 538 scenarios",True),
)
MIN_BYTES=(10<<30)+(128<<20)


def ensure(good,message):
    if not good:
        raise RuntimeError(message)


def h(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    for name in ("source-root","build-root","out-dir","verilator","yosys"):
        parser.add_argument("--"+name,type=Path,required=True)
    a=parser.parse_args()
    src,build,out,v,y=(a.source_root.resolve(strict=True),a.build_root.resolve(strict=True),
                       a.out_dir.resolve(strict=True),a.verilator.resolve(strict=True),a.yosys.resolve(strict=True))
    ensure(not build.is_relative_to(src) and out.is_relative_to(build) and out!=build and not any(out.iterdir()),
           "use a fresh external configured proof directory")
    cfg=(build/"config.mk").read_text()
    ensure(re.search(r"(?m)^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",cfg) and
           re.search(r"(?m)^XLEN\s*[:+?]?=\s*64\s*$",cfg),"requires aigpu-b2-tile RV64")
    env=dict(PATH="/usr/bin:/bin",LC_ALL="C",CCACHE_DISABLE="1")
    if "HOME" in os.environ:env["HOME"]=os.environ["HOME"]
    steps={}

    def execute(name,argv,cwd,seconds=180):
        ensure(shutil.disk_usage(out).free>=MIN_BYTES,"insufficient verified storage reserve")
        run=subprocess.run(tuple(map(str,argv)),cwd=cwd,env=env,capture_output=True,timeout=seconds,check=False)
        (out/(name+".stdout")).write_bytes(run.stdout)
        (out/(name+".stderr")).write_bytes(run.stderr)
        steps[name]=dict(argv=list(map(str,argv)),exit_code=run.returncode,
                         stdout_sha256=sha256(run.stdout).hexdigest(),stderr_sha256=sha256(run.stderr).hexdigest())
        ensure(run.returncode==0,f"{name} exited {run.returncode}")
        ensure(shutil.disk_usage(out).free>=MIN_BYTES,"verified storage reserve crossed")
        return run.stdout,run.stderr

    vver,_=execute("verilator-version",(v,"--version"),out)
    yver,_=execute("yosys-version",(y,"-V"),out)
    ensure(re.match(rb"Verilator 5\.050(?:\s|$)",vver),"unexpected Verilator")
    ensure(b"Yosys 0.71+211 (git sha1 bc7e35f27" in yver,"unexpected Yosys")
    statuses={}
    for label,owner,top,marker,packages in CASES:
        roles=(*(PACKAGES if packages else ()),RTL/(owner+".sv"),DV/(top+".sv"))
        files=[src/n for n in roles]
        bound={k.as_posix():h(f) for k,f in zip(roles,files,strict=True)}
        with tempfile.TemporaryDirectory(prefix=label+".",dir=out) as tmp:
            obj=Path(tmp)
            command=(v,"--binary","--timing","--assert","-DASSERTIONS","-Wall","-j","1",
                     "-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
                     "--Mdir",obj,"--top-module",top,*files)
            st,se=execute(label+"-translate",command,obj,240)
            ensure(not re.search(rb"(?m)^%(?:Error|Warning)",st+se),"unexpected leaf diagnostic")
            elf=obj/("V"+top)
            stdout,stderr=execute(label+"-native",(elf,),obj,60)
            ensure(not stderr and stdout.splitlines().count(marker)==1,"invalid exact leaf result marker")
            shutil.copy2(elf,out/(label+"-unit"))
            ensure(h(out/(label+"-unit"))==h(elf),"leaf ELF custody mismatch")
        net_argv=" ".join(str(f) for f in files[:-1])
        ensure(all(not re.search(r"[\s;]",str(f)) for f in files),"unsafe source location for Yosys")
        g=out/(label+"-generic.json")
        text,err=execute(label+"-generic",(y,"-Q","-T","-m","slang","-p",
            f"read_slang --top {owner} {net_argv}; synth -top {owner} -noabc; check -assert; write_json {g}"),out)
        ensure(b"Found and reported 0 problems." in text,"generic check did not pass")
        ensure(not err,"unexpected synthesis stderr")
        net=json.loads(g.read_bytes())["modules"]
        ensure(set(net)=={owner},"unexpected generic module scope")
        top=net[owner]
        ensure(not bool(int(top.get("attributes",{}).get("blackbox","0"),2)),"generic black box")
        ensure(all("LATCH" not in c["type"].upper() for c in top["cells"].values()),"generic latch inferred")
        ensure(bound=={k.as_posix():h(f) for k,f in zip(roles,files,strict=True)},"source changed")
        statuses[label]=dict(files=bound,marker=marker.decode(),ports=len(top["ports"]),
            generic_cells=len(top["cells"]),generic_sha256=h(g),elf_sha256=h(out/(label+"-unit")))
        print(marker.decode())
    summary=dict(outcome="pass",scope="isolated leaves only",verilator_sha256=h(v),yosys_sha256=h(y),units=statuses,steps=steps)
    with (out/"summary.json").open("x") as stream:
        json.dump(summary,stream,indent=2,sort_keys=True)
        stream.write("\n")
    print(f"P185 isolated leaf evidence: {out/'summary.json'}")

if __name__=="__main__":
    main()
