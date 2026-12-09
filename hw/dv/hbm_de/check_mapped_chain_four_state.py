#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay exact before/after boundary behavior in the true four-state tool."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy

run = runpy.run_path(str(Path(__file__).with_name("check_scoped_writer_mapped_b.py")))["run"]
HANDOFF = "VX_dxa_v2_b2_warm_axil_handoff.sv"
INGRESS = "VX_dxa_v2_b2_descriptor_host_ingress.sv"
BEFORE = ("b890155ff8a1335f992a319718a799dd4e4ba0cdef1a236788e1e69949422162",
          "53c985ef88848240479a50a16cab087bec3b1486eebb94d6d8e2278d4e137b9c")


def fixture_enum(source, out):
    # Icarus 14 requires explicit enum casts in ternaries. For this
    # simulation-only copy, retain exact bits, encodings and every branch.
    old = b"typedef enum logic [2:0] {IDLE, P32_OFFER, P32_OWNED, RESPOND, PARK} state_t;"
    new = (b"typedef logic [2:0] state_t;\n    localparam state_t IDLE=0, P32_OFFER=1, "
           b"P32_OWNED=2, RESPOND=3, PARK=4;")
    data = source.read_bytes()
    if data.count(old) != 1 or new in data:
        raise RuntimeError("unexpected source enum contract")
    simulated = data.replace(old,new)
    if simulated.replace(new,old) != data:
        raise RuntimeError("test-only Icarus adapter must be reversible")
    out.write_bytes(simulated)
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for opt in ("iverilog","source","configured-hw","output","before-handoff","before-ingress"):
        parser.add_argument("--"+opt,type=Path,required=True)
    args=parser.parse_args()
    iv, root, hw, work, old_h, old_i=(p.resolve() for p in
        (args.iverilog,args.source,args.configured_hw,args.output,args.before_handoff,args.before_ingress))
    if tuple(sha256(p.read_bytes()).hexdigest() for p in (old_h,old_i)) != BEFORE:
        raise RuntimeError("unexpected pre-fix sources")
    work.mkdir(parents=True,exist_ok=False)
    rtl=root/"hw/rtl"
    dv=root/"hw/dv/hbm_de"
    dxa=rtl/"dxa/v2"
    run([iv,"-V"],work,"tool.log",marker=b"Icarus Verilog version 14.")
    for kind, before, leaf, top, inputs, expected in (
        ("handoff",old_h,dxa/HANDOFF,"tb_warm_handoff_four_state",
         [rtl/"cp/VX_cp_axil_s_if.sv"],b"WARM_HANDOFF_FOUR_STATE_PASS checks=142 vectors=18"),
        ("ingress",old_i,dxa/INGRESS,"tb_descriptor_ingress_four_state",
         [dxa/"VX_dxa_v2_b2_descriptor_queue_pkg.sv",dxa/"VX_dxa_v2_guarded_descriptor_fetch.sv",
          dxa/"VX_dxa_v2_b2_descriptor_axi_reader.sv"],
         b"DESCRIPTOR_INGRESS_FOUR_STATE_PASS checks=70 cases=9"),
    ):
        outputs=[]
        for label,f in (("before",before),("fixed",leaf)):
            if kind=="ingress":
                f=fixture_enum(f,work/f"{kind}-{label}-icarus.sv")
            image=work/f"{kind}-{label}.vvp"
            result=run([iv,"-g2012","-s",top,"-I"+str(hw),"-I"+str(rtl),"-I"+str(rtl/"libs"),
                        "-o",image,*inputs,f,dv/(top+".sv")],work,f"{kind}-{label}-compile.log")
            if result:
                raise RuntimeError(f"{kind} {label} had unexpected compile diagnostics")
            outputs.append(run([iv.with_name("vvp"),image],work,f"{kind}-{label}-run.log",marker=expected))
        if outputs[0] != outputs[1]:
            raise RuntimeError(f"{kind}: changed four-state trajectory")
    print("MAPPED_CHAIN_FOUR_STATE_PASS handoff_checks=142 ingress_checks=70 per_revision=212")


if __name__ == "__main__":
    main()
