#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the exact default owner and an independent opt-in closeout witness."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shlex
import subprocess
import sys

TOP="tb_p162_kpair_result_verify_owner"


def h(path):
    return sha256(path.read_bytes()).hexdigest()


def run(cmd,cwd,log,expected=0):
    r=subprocess.run(cmd,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=False)
    (cwd/log).write_bytes(r.stdout)
    if r.returncode!=expected:
        raise RuntimeError(f"{log}: command exited {r.returncode}")
    return r.stdout


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("verilator","source","configured-hw","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    a=parser.parse_args()
    v,source,config,out=map(Path.resolve,(a.verilator,a.source,a.configured_hw,a.output))
    out.mkdir(parents=True,exist_ok=False)
    dv=source/"hw/dv/hbm_de"
    rtl=source/"hw/rtl"
    leaf=rtl/"dxa/v2/VX_dxa_v2_guarded_kpair_result_verify_owner.sv"
    original=dv/(TOP+".sv")
    bin_version=run([v,"--version"],out,"tool.log").decode().strip()
    if not bin_version.startswith("Verilator 5.050 "):
        raise RuntimeError("unpinned Verilator version")
    evidence={}
    for profile,marker in (("default","PASS p162_kpair_result_verify_owner checks=456 scenarios=20"),
                           ("revoke","P211_VERIFY_REVOKE_OWNER_PASS checks=221 cases=4"),
                           ("bypass","verification escaped before a paid revoke")):
        root=out/profile
        root.mkdir()
        fixture=original
        if profile!="default":
            fixture=root/(TOP+".sv")
            run([sys.executable,"-I","-S","-B",dv/"project_p211_verify_window_leaf_test.py",
                 "--source",original,"--out",fixture],root,"project.log")
            if profile=="bypass":
                selected=b".REVOKE_VERIFY_WINDOW(1'b1)"
                raw=fixture.read_bytes()
                if raw.count(selected)!=1:
                    raise RuntimeError("occupancy proof bypass must vary only one enable")
                fixture.write_bytes(raw.replace(selected,b".REVOKE_VERIFY_WINDOW(1'b0)"))
        obj=root/"obj"
        files=(rtl/"tmem/VX_tmem_pkg.sv",rtl/"tcu/v2/VX_tcu_v2_pkg.sv",leaf,fixture)
        output=run([v,"--binary","--timing","--assert","-Wall","-DASSERTIONS","-DSIMULATION",
                    "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
                    *("-I"+str(x) for x in (config,rtl,rtl/"libs",rtl/"tcu/v2",rtl/"tmem")),
                    "--Mdir",obj,"--top-module",TOP,*files],root,"build.log")
        if b"%Warning" in output or b"%Error" in output:
            raise RuntimeError(f"{profile}: unexpected frontend diagnostics")
        elf=obj/("V"+TOP)
        record=elf.with_name(elf.name+"__verFiles.dat")
        opened={}
        for raw in record.read_text().splitlines():
            if raw.startswith("S "):
                f=Path(shlex.split(raw)[-1]).resolve(strict=True)
                if f in opened or not f.is_file():
                    raise RuntimeError(f"{profile}: repeated opened path")
                opened[f]=h(f)
        if len(opened)!=7 or any(f not in opened for f in files):
            raise RuntimeError(f"{profile}: unexpected strict native input closure")
        raw=run([elf],root,"run.log",expected=(1 if profile=="bypass" else 0))
        terminal=raw.decode().splitlines()[0]
        if (profile!="bypass" and terminal!=marker) or (profile=="bypass" and marker not in terminal):
            raise RuntimeError(f"{profile}: unexpected exact checklist")
        evidence[profile]={"tool":bin_version,"elf_sha256":h(elf),"fixture_sha256":h(fixture),
                           "receipt":marker,"native_opens":{str(f):s for f,s in opened.items()}}
    (out/"receipt.json").write_text(json.dumps(evidence,indent=2,sort_keys=True)+"\n")
    print("P211_VERIFY_WINDOW_LEAF_PASS default=456/20 opt_in=221/4 bypass=1")


if __name__=="__main__":
    main()
