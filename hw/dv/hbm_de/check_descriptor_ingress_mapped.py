#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check descriptor ingress mapped against the real P32 validator and reader."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy

run = runpy.run_path(str(Path(__file__).with_name("check_scoped_writer_mapped_b.py")))["run"]
TOP = "VX_dxa_v2_b2_descriptor_host_ingress"
BASE = "53c985ef88848240479a50a16cab087bec3b1486eebb94d6d8e2278d4e137b9c"


def lower(y, root, work, label, ingress):
    rtl = root / "hw/rtl/dxa/v2"
    alias = work / label
    alias.mkdir()
    sources = (
        rtl/"VX_dxa_v2_b2_descriptor_queue_pkg.sv",
        rtl/"VX_dxa_v2_guarded_descriptor_fetch.sv",
        rtl/"VX_dxa_v2_b2_descriptor_axi_reader.sv",
        ingress,
    )
    for i,role in enumerate(sources):
        (alias/f"rtl{i}.sv").symlink_to(role.resolve(strict=True))
    files=" ".join(f"{label}/rtl{i}.sv" for i in range(len(sources)))
    cmd = (f"read_slang --top {TOP} {files}; synth -top {TOP} -flatten -noabc; "
           f"check -assert; write_json {label}.json")
    run([y,"-m","slang","-p",cmd],work,label+"-map.log")


def trace(end, ticket, epoch, *, successful=False):
    defaults = {
        "reset":0, "protected_enable":1, "stop_new":0, "queue_parked":0,
        "queue_staged_tail":0, "queue_slot_live":0, "ingest_valid":0,
        "ingest_ticket":ticket, "ingest_epoch":epoch, "ingest_tag":0xA3,
        "staged_ready":1, "ingest_rsp_ready":0, "axi_arready":0,
        "axi_rvalid":0, "axi_rid":0, "axi_rlast":1, "axi_rresp":2,
        "axi_rdata":0,
    }
    overrides = {
        1:{"reset":1},
        2:{"ingest_valid":1},
        6:{"axi_arready":1},
        7:{"axi_rvalid":1},
        11:{"ingest_rsp_ready":1},
    }
    if successful:
        # Canonical rank-one LE128 record. P32 sees these two stock AXI
        # returns, rather than a fake validator or injected staged record.
        record = bytearray(128)
        record[:8] = bytes.fromhex("44 58 41 32 01 01 02 00")
        for offset, width, value in ((8,4,0x200),(16,2,1),(26,2,1),(56,6,4),(94,4,4)):
            record[offset:offset+width] = value.to_bytes(width,"little")
        defaults.update(staged_ready=0, axi_rresp=0)
        overrides[7].update(axi_rdata=f"512'h{int.from_bytes(record[:64],'little'):0128x}")
        del overrides[11]
        overrides.update({
            11:{"axi_arready":1},
            12:{"axi_rvalid":1,"axi_rdata":f"512'h{int.from_bytes(record[64:],'little'):0128x}"},
            18:{"staged_ready":1},
            21:{"ingest_rsp_ready":1},
        })
    # Concrete binary input trace; initial register values are arbitrary.
    # The first sampled reset must establish the required state.
    cmd = [f"sat -seq {end}"]
    cmd.extend(f"-set {key} {val}" for key,val in defaults.items())
    cmd.extend(f"-set-at {edge} {key} {val}" for edge,values in overrides.items()
               if edge <= end for key,val in values.items())
    return " ".join(cmd)


def prove(y, work, label, case, ticket, epoch, props, *, inverse=False, successful=False):
    by_edge = {}
    for edge,port,value in props:
        by_edge.setdefault(edge,[]).append((port,value))
    # Release SAT memory between time depths; retaining many unrollings
    # in a single Yosys process makes this large exact data path impractical.
    for edge,checks in by_edge.items():
        query = trace(edge,ticket,epoch,successful=successful) + f" -prove-skip {edge-1}"
        query += "".join(f" -prove {port} {value}" for port,value in checks)
        query += " -falsify" if inverse else " -verify"
        output = run([y,"-p",f"read_json {label}.json; {query}"],
                     work,f"{label}-{case}-t{edge}-sat.log")
        terminal=b"model found: FAIL!" if inverse else b"no model found: SUCCESS!"
        if output.count(terminal) != 1:
            raise RuntimeError(f"{case}: missing mapped proof receipt at edge {edge}")
    return len(props)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for opt in ("yosys","source","pre-fix","output"):
        parser.add_argument("--"+opt,type=Path,required=True)
    options=parser.parse_args()
    y,root,pre,work = (p.resolve() for p in
                       (options.yosys,options.source,options.pre_fix,options.output))
    if sha256(pre.read_bytes()).hexdigest() != BASE:
        raise RuntimeError("incorrect archived pre-fix ingress")
    work.mkdir(parents=True,exist_ok=False)
    run([y,"-V"],work,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    lower(y,root,work,"before",pre)
    lower(y,root,work,"fixed",root/f"hw/rtl/dxa/v2/{TOP}.sv")
    props = [
        (2,"ingest_ready",1),(3,"ingest_rsp_valid",0),(5,"axi_arvalid",1),
        (5,"axi_araddr",0x8000),(5,"axi_arlen",0),(5,"axi_arsize",6),
        (5,"axi_arburst",1),(6,"axi_arvalid",1),(6,"axi_araddr",0x8000),
        (7,"axi_rready",1),(10,"ingest_rsp_valid",1),(10,"ingest_rsp_status",2),
        (10,"ingest_rsp_ticket",64),(10,"ingest_rsp_epoch",0x412),
        (10,"ingest_rsp_tag",0xA3),(10,"ingest_rsp_meta_beats",0),
        (10,"ingest_rsp_stage_paid",0),(10,"staged_valid",0),
        (10,"ingress_protocol_fault",0),(11,"ingest_rsp_valid",1),
        (11,"ingest_rsp_status",2),(12,"ingest_rsp_valid",0),
    ]
    n = prove(y,work,"fixed","eligible",64,0x412,props)
    checked_stage = [
        (5,"axi_arvalid",1),(5,"axi_araddr",0x8000),(6,"axi_arvalid",1),(7,"axi_rready",1),
        (10,"axi_arvalid",1),(10,"axi_araddr",0x8040),(11,"axi_arvalid",1),(12,"axi_rready",1),
        (17,"staged_valid",1),(17,"staged_ticket",64),(17,"staged_epoch",0x412),
        (17,"ingest_rsp_valid",0),(18,"staged_valid",1),(18,"staged_ticket",64),
        (20,"staged_valid",0),(20,"ingest_rsp_valid",1),(20,"ingest_rsp_ticket",64),
        (20,"ingest_rsp_epoch",0x412),(20,"ingest_rsp_tag",0xA3),(20,"ingest_rsp_status",0),
        (20,"ingest_rsp_meta_beats",2),(20,"ingest_rsp_stage_paid",1),
        (20,"ingress_protocol_fault",0),(21,"ingest_rsp_valid",1),
        (21,"ingest_rsp_stage_paid",1),(22,"ingest_rsp_valid",0),(22,"ingest_ready",1),
    ]
    n += prove(y,work,"fixed","checked-stage",64,0x412,checked_stage,successful=True)
    reject = [(2,"ingest_ready",1),(3,"ingest_rsp_valid",1),
              (3,"ingest_rsp_status",6),(5,"axi_arvalid",0),
              (5,"staged_valid",0),(5,"ingress_protocol_fault",0)]
    n += prove(y,work,"fixed","wrong-ticket",128,0x412,reject)
    n += prove(y,work,"fixed","invalid-epoch",64,0,reject)
    prior = prove(y,work,"before","false-denied",64,0x412,reject)
    inverse = prove(y,work,"before","reachable-real-read",64,0x412,
                    [(5,"axi_arvalid",1)],inverse=True)
    print(f"DESCRIPTOR_INGRESS_MAPPED_PASS proofs={n} prior_denial={prior} prefixed_counterexamples={inverse}")


if __name__ == "__main__":
    main()
