#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay original TMEM routing and explicit X/Z paid-receipt trial."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy

run=runpy.run_path(str(Path(__file__).with_name("check_scoped_writer_mapped_b.py")))["run"]
ROUTE="VX_dxa_v2_tmem_kpair_retire_route.sv"
BASE="b4916c331819f2d5328dac8f4188e8041c1a3e94048d08558a80239c4ce666ed"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for opt in ("iverilog","source","pre-fix","output"):
        parser.add_argument("--"+opt,type=Path,required=True)
    args=parser.parse_args()
    iv,root,prior,work=map(Path.resolve,(args.iverilog,args.source,args.pre_fix,args.output))
    if sha256(prior.read_bytes()).hexdigest()!=BASE:
        raise RuntimeError("unexpected prior immutable route")
    work.mkdir(parents=True,exist_ok=False)
    run([iv,"-V"],work,"tool.log",marker=b"Icarus Verilog version 14.")
    rtl=root/"hw/rtl"
    dv=root/"hw/dv/hbm_de"
    dxa=rtl/"dxa/v2"
    for top,expected in (
        ("tb_p160_retire_route",b"PASS p160_retire_route checks=87"),
        ("tb_tmem_retire_route_paid_four_state",b"TMEM_RETIRE_ROUTE_PAID_FOUR_STATE_PASS checks=22 unknown_receipts=6"),
    ):
        output=[]
        for label,source in (("before",prior),("fixed",dxa/ROUTE)):
            raw_base=f"{top}-{label}"
            image=work/(raw_base+".vvp")
            log=run([iv,"-g2012","-s",top,"-o",image,rtl/"tmem/VX_tmem_pkg.sv",
                     dxa/"VX_dxa_v2_tmem_shared_ports_pkg.sv",source,dv/(top+".sv")],work,raw_base+"-compile.log")
            if log:
                raise RuntimeError("unexpected true four-state compile diagnostics")
            output.append(run([iv.with_name("vvp"),image],work,raw_base+"-run.log",marker=expected))
        if output[0]!=output[1]:
            raise RuntimeError("TMEM route changed its four-state behavior")
    print("TMEM_RETIRE_ROUTE_FOUR_STATE_PASS existing=87 unknown_vectors=6 directed=22 checks_per_revision=109")


if __name__=="__main__":
    main()
