#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact published P92 passive board over the P150 cadence owner."""
import argparse
import hashlib
import json
from pathlib import Path
import re

INPUT = ("d1d44cb2af55de689fd60742cf9f397e48a0423b75b5005d7c1985290ed8ffea",
         "de4a0a1b60aea006ddec923949f4ce914c77fc9c")
OUTPUT = "tb_hbm3e_axi_banked_guarded_rs_autonomous_top.sv"
AUTONOMOUS = {
    "arm_valid":("input",1),"arm_ready":("output",1),"arm_epoch":("input",32),
    "arm_period_cycles":("input",32),"arm_rounds":("input",8),
    "disable_valid":("input",1),"disable_ready":("output",1),"disable_epoch":("input",32),
    "active":("output",1),"stopping":("output",1),"parked":("output",1),
    "patrol_owner_protocol_fault":("output",1),
    "round_valid":("output",1),"round_ready":("input",1),
    "round_epoch":("output",32),"round_index":("output",8),
}


def pins(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(f"blob {len(data)}\x00".encode()+data).hexdigest())


def project(raw):
    if pins(raw)!=INPUT:
        raise ValueError("not the byte-exact P92 generated passive board")
    source=raw.decode("ascii")
    t=source
    acts=[]
    def swap(a,b):
        nonlocal t
        if t.count(a)!=1:
            raise ValueError(f"ambiguous exact P92 board anchor: {a[:96]!r}")
        i=t.index(a)
        t=t[:i]+b+t[i+len(a):]
        acts.append((i,a,b))

    swap("// Passive exact-source board: authentic AXI, one mounted RS1 span and four physical lanes.",
         "// Passive exact-source board: original mounted AXI/RS1 span and autonomous transaction owner.")
    swap("module tb_hbm3e_axi_banked_guarded_rs_span_top (", "module "+OUTPUT.removesuffix(".sv")+" (")
    raw_fields={}
    for line in source.splitlines():
        hit=re.fullmatch(r"    output wire\s+(\[\d+:0\])\s+(span_rsp_[a-z_]+)( \[4\])?,",line)
        if hit:
            w,n,dim=hit.groups()
            raw_fields[n]=("round_span_tag" if n=="span_rsp_tag" else n.replace("span_rsp_","round_"),w,dim or "")
    if len(raw_fields)!=20:
        raise ValueError(f"unexpected P92 complete raw span packet {len(raw_fields)}")
    added=""
    for n,(dr,w) in AUTONOMOUS.items():
        dim="" if w==1 else f"[{w-1}:0] "
        added+=f"    {dr:6} wire {dim}{n},\n"
    for n,w,dim in raw_fields.values():
        added+=f"    output wire {w} {n}{dim},\n"
    anchor="    input wire reset,\n"
    swap(anchor,anchor+added+"\n")
    for line in source.splitlines():
        exact=re.fullmatch(r"    input  wire\s+(?:\[\d+:0\]\s+)?(span_run_[a-z_]+|span_rsp_ready),",line)
        if exact:
            swap(line,line.replace("input  wire","output wire",1))
    # Byte-exact nesting of the original real probes under the unchanged P92.
    old=t
    count=old.count("u_dut.")
    new=old.replace("u_dut.","u_dut.u_span.")
    if new.count("u_dut.u_span.")!=count:
        raise ValueError("unexpected prior product nesting")
    swap(old,new)
    first="    VX_hbm3e_axi_banked_guarded_rs_span_top #(.GUARD_DEPTH(4)) u_dut (\n"
    after="    assign bridge_req_valid = u_dut.u_span.req_valid;\n"
    i,j=t.index(first),t.index(after)
    original_instance=t[i:j]
    old_ports=re.findall(r"\.([a-z][a-z0-9_]*)",original_instance)
    if len(old_ports)!=97 or len(set(old_ports))!=len(old_ports):
        raise ValueError(f"original P92 product port list changed: {len(old_ports)}")
    old_internal=[x for x in old_ports if x.startswith(("span_run_","span_rsp_"))]
    conn=[x for x in old_ports if x not in old_internal]+list(AUTONOMOUS)+[x[0] for x in raw_fields.values()]
    if len(conn)!=103 or len(set(conn))!=len(conn):
        raise ValueError(f"unexpected P150 public connection list: {len(conn)}")
    swap(original_instance,"    VX_hbm3e_axi_banked_guarded_rs_autonomous_top #(.GUARD_DEPTH(4)) u_dut (\n"
         +",\n".join("        ."+n for n in conn)+"\n    );\n\n"
         +"\n".join(f"    assign {n} = u_dut.u_span.{n};" for n in old_internal)+"\n\n")
    inverse=t
    for at,a,b in reversed(acts):
        if inverse[at:at+len(b)]!=b:
            raise ValueError("changed inverse anchor")
        inverse=inverse[:at]+a+inverse[at+len(b):]
    if inverse!=source:
        raise ValueError("exact inverse did not recover P92")
    return t.encode("ascii"),len(acts)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    opt=p.add_mutually_exclusive_group(required=True)
    opt.add_argument("--check",action="store_true")
    opt.add_argument("--out-dir",type=Path)
    args=p.parse_args()
    try:
        data,edits=project(args.source.read_bytes())
        if args.out_dir:
            args.out_dir.mkdir(parents=False,exist_ok=False)
            with (args.out_dir/OUTPUT).open("xb") as f:f.write(data)
    except (ValueError,OSError) as exc:
        p.exit(1,f"P150 board: {exc}\n")
    sha,git=pins(data)
    print(json.dumps(dict(filename=OUTPUT,sha256=sha,git_blob=git,bytes=len(data),edits=edits,
                          inverse_verified=True,input_sha256=INPUT[0],input_git_blob=INPUT[1]),sort_keys=True))


if __name__=="__main__":
    main()
