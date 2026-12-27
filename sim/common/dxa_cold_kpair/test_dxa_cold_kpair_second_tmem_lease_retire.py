# SPDX-License-Identifier: Apache-2.0
"""Named P245 physical allocator/typed close replay on exact on/off models."""
import argparse
import gzip
import json
from pathlib import Path
import runpy


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def unpack(word, fields):
    values = {}
    for name, width in fields:
        values[name] = word % (1 << width)
        word >>= width
    need(word == 0, "unexpected extra bits in actual stock word")
    return values


def exact_stock_trace(log, retire):
    """Decode all original packed fields independently of the C++ monitor."""
    rows = log.split(",")
    need(len(rows) == 4, "expected both accepted stock commands and both registered stock replies")
    received = []
    for row in rows:
        cycle, command, op, req, rsp, query_valid, entry = row.split(":")
        received.append((int(cycle), int(command), int(op), int(req,16), int(rsp,16), int(query_valid), int(entry,16)))
    clocks = [x[0] for x in received]
    need(0 < clocks[0] and clocks[0]+1 == clocks[1] < clocks[2] and clocks[2]+1 == clocks[3],
         "actual stock requests must have distinct next-edge registered responses")
    req_fmt=(("owner",5),("dual",1),("swizzle",2),("rows",8),("cols",10),("offset",9),("region",4),("dealloc",1))
    rsp_fmt=(("alternate",9),("cols",10),("offset",9),("region",4),("status",3),("valid",1))
    entry_fmt=(("mask",16),("owner",5),("swizzle",2),("rows",8),("cols",10),("offset",9),("region",4),
               ("dual",1),("active",1),("allocated",1))
    expected_req=dict(owner=2,dual=0,swizzle=0,rows=32,cols=64,offset=0,region=1,dealloc=0)
    expected_rsp=dict(alternate=0,cols=64,offset=0,region=1,status=0,valid=1)
    need([x[1:3] for x in received]==[(1,1 if retire else 0),(0,0),(1,2),(0,0)],
         "not an actual ALLOC/DEALLOC then independent QUERY")
    for index in (0,2):
        row=received[index]
        target=dict(expected_req,dealloc=int(retire and index==0))
        need(unpack(row[3],req_fmt)==target and row[4:]==(0,0,0), "wrong actual native command tuple")
    _,_,_,req,rsp,valid,entry=received[1]
    need(not req and unpack(rsp,rsp_fmt)==expected_rsp and not valid and not entry,
         "wrong registered response from the owned allocator transfer")
    _,_,_,req,rsp,valid,entry=received[3]
    if retire:
        need(not req and valid==1 and not entry and unpack(rsp,rsp_fmt)==dict(expected_rsp,cols=0,status=5),
             "empty QUERY must really report NOT_ALLOCED and all-zero native entry")
    else:
        wanted=dict(mask=3,owner=2,swizzle=0,rows=32,cols=64,offset=0,region=1,dual=0,active=0,allocated=1)
        need(not req and valid==1 and unpack(rsp,rsp_fmt)==expected_rsp and unpack(entry,entry_fmt)==wanted,
             "allocated QUERY must be the exact reserved physical TMEM region")
    return clocks


def exact_retire_fault_observation(label, stock, observed, retire_clocks=()):
    """Independent pin/cycle contract; the booked case is an upper diagnosis."""
    replay_fields = ("replay_probe_cycle", "row_fault_cycle", "replay_denied",
                     "replay_epoch", "replay_prepare_id", "replay_desc", "replay_tag")
    alias_fields = ("fresh_cookie_ready", "stale_cookie", "stale_cookie_denied")
    need(stock["native_lease_fault_samples"] == stock["raw_access_samples"] == "0",
         label+": unexpected actual lower stock diagnostic or data/guard activity")
    if label == "booked_fault":
        row=observed["SECOND_RESULT_READBACK"]
        need(row["accepted"] == row["paid"] == row["ld_paid"] == "1" and row["status"] == row["ld_status"] == "0",
             "replayed P239 pins must come from the earlier paid native row")
        need(stock["replay_denied"] == "1"
             and all(stock["replay_"+key] == row[key] for key in ("epoch","prepare_id","desc","tag")),
             "retired P239 tuple must be observed denied exactly once, not simply requested")
        probe, fault=int(stock["replay_probe_cycle"]),int(stock["row_fault_cycle"])
        need(len(retire_clocks)==4 and 0 < int(stock["lower_cmd_cycle"]) < probe == retire_clocks[0]
             and fault == probe+1 == retire_clocks[1] < retire_clocks[2] < retire_clocks[3]
             < int(stock["lower_paid_cycle"]) < int(stock["public_paid_cycle"])
             and stock["lower_status"] == "0" and stock["lower_stock_seen"] == "3",
             "P239 registered diagnosis must be observed after owned DEALLOC, with both distinct native payments before lower success")
    else:
        need(all(stock[key] == "0" for key in replay_fields),label+": spurious row replay or fault")
    if label == "stale_cookie":
        old=observed["LEASE_CLOSE"]
        second=observed["SECOND_LEASE"]
        need(old["paid"] == second["paid"] == "1" and old["status"] == "0"
             and int(old["prepare_id"]) < int(second["prepare_id"])
             and stock["fresh_cookie_ready"] == "1" and stock["stale_cookie_denied"] == "4"
             and stock["stale_cookie"] == old["prepare_id"], "old-cookie reject must be observed against the earlier paid lease")
    else:
        need(all(stock[key] == "0" for key in alias_fields),label+": spurious public cookie check")


def main(argv=None, *, retained=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("binary","build-receipt","retire-off-binary","retire-off-build-receipt","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args(argv)
    root=Path(__file__).resolve().parent
    lower=runpy.run_path(str(root/"test_dxa_cold_kpair_second_host_result.py"))
    sha,i32,encode,decode,parse,raw=lower["get_sources"](root)
    on,on_receipt,off,off_receipt=(p.resolve(strict=True) for p in (
        args.binary,args.build_receipt,args.retire_off_binary,args.retire_off_build_receipt))
    a=lower["verify_build"](on,on_receipt,True,sha,root,second_tmem=True)
    b=lower["verify_build"](off,off_receipt,True,sha,root)
    need(sha(on)!=sha(off) and a["ordered_rtl"]==b["ordered_rtl"]
         and len(a["ordered_rtl"]) in (129,133)  # Both ordered closures/flags were independently checked above.
         and any(path.endswith("/VX_dxa_v2_second_paid_tmem_lease_retire_owner.sv") for path in a["ordered_rtl"])
         and all(a[k]==b[k] for k in ("source_head","source_tree","manifest_sha256","cpp_roles")),
         "a separate compiled-off sibling on the identical exact source is mandatory")
    h="dxa_cold_kpair_second_tmem_evidence.h"
    need(a["second_tmem_evidence_header"]=={str(Path("sim/common/dxa_cold_kpair")/h):sha(root/h)},
         "unbound P245 host audit layout")
    out=args.output.resolve()
    proof_io = runpy.run_path(str(Path(__file__).with_name("cold_pair_file_proof.py")))["FileProof"](out, retained)
    first_path,second_path=out/"first.input",out/"second.input"
    first=raw("lz4")[0]
    second=bytes(byte^((69*index+157)&255) for index,byte in enumerate(first))
    proof_io.put(first_path, gzip.compress(first,mtime=0))
    proof_io.put(second_path, gzip.compress(second,mtime=0))
    first_cpu,second_cpu=(i32(gzip.decompress(path.read_bytes())) for path in (first_path,second_path))
    need(first_cpu!=second_cpu and decode(encode(second_cpu))==second_cpu, "independent pair must discriminate")
    cases={}

    def run(case, program, mode, flags, status, *, second_input=True, logs=True):
        cmd=[str(program),*mode,"--codec","gzip"]
        if second_input:
            cmd.extend(("--second-gzip-input",str(second_path)))
        cmd.extend((*flags,str(first_path)))
        result = proof_io.invoke(case, cmd)
        log,payload=out/(case+".log"),out/(case+".output")
        need(result.returncode==status,case+": unexpected exit")
        if status:
            need(not result.stdout,case+": failure leaked binary stdout")
        cases[case]=dict(argv=cmd, exit_code=status, stdout_sha256=sha(payload), stderr_sha256=sha(log))
        return result,parse(result.stderr if mode else result.stdout) if logs else {}

    audits=["--audit-second-host-pins","--audit-second-verify-pins","--audit-second-write-pins"]
    for mode, flags, has_second, label in (
        ([],[],False,"ordinary"),
        (["--binary-result"],[],False,"first_raw"),
        (["--framed-results"],["--second-result-host",*audits],True,"p244_pair"),
    ):
        upper,obs=run(label+"_on",on,mode,flags,0,second_input=has_second)
        lower_bin,_=run(label+"_off",off,mode,flags,0,second_input=has_second)
        need((upper.stdout,upper.stderr)==(lower_bin.stdout,lower_bin.stderr)
             and not any(key.startswith("SECOND_TMEM_") for key in obs),
             "compiled OFF changed original CLI, first packet, or exact framed pair")
        if label=="first_raw":
            need(upper.stdout==first_cpu, "original first raw bytes changed")
        if label=="p244_pair":
            predecessor=obs; legacy_pair=upper.stdout
    frames=lower["decode_frame"](legacy_pair)
    need([x["data"] for x in frames]==[first_cpu.hex(),second_cpu.hex()]
         and [x["dst"] for x in frames]==[768,832]
         and frames[0]["epoch"]!=frames[1]["epoch"], "predecessor's independent exact frame")
    btot=predecessor["SIM"]

    flags=["--second-tmem-lease-retire",*audits]
    for label, mode, extra, status in (
        ("framed",["--framed-results"],[],0),
        ("raw_first",["--binary-result"],[],0),
        ("stale_cookie",["--framed-results"],["--second-tmem-retire-stale-cookie-control"],1),
        ("booked_fault",["--framed-results"],["--second-tmem-retire-booked-fault-control"],1),
        ("compute_cancel",["--framed-results"],["--second-compute-abort-control"],2),
        ("retired_host",["--framed-results"],["--second-host-stale-tag-control"],1),
        ("late_host_fault",["--framed-results"],["--second-host-held-fault-control"],1),
        ("read_media_error",["--framed-results"],["--fail-second-result-read"],2),
    ):
        proc,obs=run(label,on,mode,[*flags,*extra],status)
        setup=obs["SECOND_LEASE"]
        tmem,stock,host,total=(obs[key] for key in ("SECOND_TMEM_LEASE_RETIRE","SECOND_TMEM_STOCK","SECOND_HOST","SIM"))
        cases[label].update(tmem=tmem,native=stock,second_host=host,total=total)
        need(obs["PAYLOAD"]==predecessor["PAYLOAD"] and setup["paid"]==setup["live"]=="1"
             and setup["stock_seen"]=="3" and setup["alloc"]==setup["query"]=="0",
             "the original paid packet and real secondary setup must precede any retirement")
        setup_clocks=exact_stock_trace(stock["setup"],False)
        stamp=lambda k: int(stock[k])
        need(0 < stamp("first_host_cycle") < stamp("setup_cmd_cycle") < setup_clocks[0]
             < setup_clocks[-1] < stamp("setup_paid_cycle"), "first host and actual second setup order")
        if label in ("framed","raw_first"):
            need(proc.stdout==(legacy_pair if label=="framed" else first_cpu),
                 "P245 must not alter, concatenate or add any third file packet")
        if label in ("framed","raw_first","stale_cookie","booked_fault"):
            need(obs["SECOND_HOST"]==predecessor["SECOND_HOST"] and obs["SECOND_HOST_DATA"]==predecessor["SECOND_HOST_DATA"]
                 and obs["SECOND_VERIFY_REVOKE"]==predecessor["SECOND_VERIFY_REVOKE"]
                 and obs["SECOND_WRITE_CLOSE_REVOKE"]==predecessor["SECOND_WRITE_CLOSE_REVOKE"]
                 and obs["SECOND_RESULT_WRITE_CLOSE"]==predecessor["SECOND_RESULT_WRITE_CLOSE"],
                 "clean, exact prior P244 and both actual paid HBM revokes must remain unchanged")
            pin=obs["SECOND_VERIFY_PHY"]
            need(pin["issued"]==pin["paid"]=="1" and pin["token"]==pin["return_token"] and pin["beat"]=="13"
                 and decode(bytes.fromhex(pin["codeword"]))==second_cpu
                 and obs["SECOND_HOST_DATA"]==dict(visible=second_cpu.hex(), paid=second_cpu.hex()),
                 "second host payload not bound to actual native HBM return and independent reference")
            need(stamp("setup_paid_cycle") < stamp("second_host_cycle")
                 and total["undrained"]=="0" and total["media_idle"]=="1" and total["timed_out"]=="0"
                 and all(total[k]==btot[k] and tmem[k]=="0" for k in ("phy_reads","phy_writes","phy_paid")),
                 "retirement added PHY work/undrained obligations or preceded second host payment")
            delta=int(label!="stale_cookie")
            need(all(int(total[k])==int(btot[k])+delta for k in ("commands","host_paid")),
                 "retirement must add precisely one accepted command and one paid typed report, or neither")
        if label in ("framed","raw_first","booked_fault"):
            fault=label=="booked_fault"
            retire_clocks=exact_stock_trace(stock["retire"],True)
            exact_retire_fault_observation(label,stock,obs,retire_clocks)
            need(stamp("second_host_cycle") < stamp("retire_cmd_cycle") < stamp("lower_cmd_cycle") < retire_clocks[0]
                 < retire_clocks[-1] < stamp("lower_paid_cycle") < stamp("public_paid_cycle"), "actual retire/pay trace ordering")
            need(stock["lower_cmd_id"]==stock["lower_rsp_id"]==host["prepare_id"]==setup["prepare_id"]
                 and stock["lower_status"]=="0" and stock["lower_stock_seen"]=="3",
                 "private stock terminal not actually paid after both native transfers")
            need(tmem==dict(accepted="1",paid="1",held="11",epoch=host["epoch"],prepare_id=host["prepare_id"],desc=host["desc"],
                 region="1",owner="2",status="3" if fault else "0",stock_seen="3",lower_paid="1",fenced="1",
                 stock_empty="1",reuse="0" if fault else "1",allocation_live="0",lease_confirmed="0",
                 alias_denied="0",probe=str(int(fault)),fault_retired=str(int(fault)),timeout="0",
                 phy_reads="0",phy_writes="0",phy_paid="0",repeat_retire_blocked="4",third_setup_blocked="4",third_host_blocked="4"),
                 "exact public retirement, native emptiness, paid fault drain or third-operation boundary mismatch")
            need((stamp("reuse_cycle")==0 if fault else stamp("public_paid_cycle")<stamp("reuse_cycle"))
                 and total["outcome"]==("protocol_fault" if fault else "complete"),
                 "faulty or unpaid retirement cannot advertise settled reuse")
        else:
            exact_retire_fault_observation(label,stock,obs)
            keys=("retire_cmd_cycle","lower_cmd_cycle","lower_cmd_id","lower_paid_cycle","lower_rsp_id",
                  "lower_status","lower_stock_seen","public_paid_cycle","reuse_cycle")
            need(not stock["retire"] and all(stock[k]=="0" for k in keys), "denied run had native allocator side effects")
            if label=="stale_cookie":
                expected={"allocation_live":"1","lease_confirmed":"1","alias_denied":"1"}
                need(all(value==expected.get(key,"0") for key,value in tmem.items())
                    and total["outcome"]=="protocol_fault","stale cookie must leave the genuine second lease allocated")
            else:
                need(all(value=="0" for value in tmem.values()),"failed/canceled preceding stage falsely paid retirement")
            if label=="compute_cancel":
                need(obs["SECOND_WRITEBACK_CANCEL"]["native_commits"]=="0" and not stamp("second_host_cycle"),
                     "a paid cancel cannot authorize a second host packet or teardown")
            if label=="late_host_fault":
                need(stamp("setup_paid_cycle")<stamp("second_host_cycle") and host["paid"]==host["fault_retired"]=="1",
                     "a truly paid but unhealthy host terminal cannot authorize retirement")
            if label=="read_media_error":
                need(obs["SECOND_RESULT_VERIFY"]["read_status"]=="5" and not stamp("second_host_cycle"),
                     "genuine read failure cannot authorize a second host or teardown")

    for case, program, bad_flags in (
        ("compiled_off_refuses_retire",off,["--second-tmem-lease-retire"]),
        ("control_requires_retire",on,["--second-result-host","--second-tmem-retire-booked-fault-control"]),
    ):
        rejected,_=run(case,program,["--framed-results"],bad_flags,1,logs=False)
        usage=(b"usage: dxa-cold-kpair-sim INPUT.gz\n"
               b"   or: dxa-cold-kpair-sim --binary-result INPUT.gz\n"
               b"selectable profile: --codec gzip|lz4|snappy; raw codecs require --expected-crc32 HEX\n")
        wanted=usage if case=="compiled_off_refuses_retire" else b""
        need(rejected.stderr==wanted,"unsupported request must produce only its exact pre-startup diagnostic")
    proof_io.receipt(json.dumps(dict(source_head=a["source_head"],source_tree=a["source_tree"],
        on_elf_sha256=sha(on),off_elf_sha256=sha(off),on_build_sha256=sha(on_receipt),off_build_sha256=sha(off_receipt),
        first_input_sha256=sha(first_path),second_input_sha256=sha(second_path),first=first_cpu.hex(),second=second_cpu.hex(),
        cases=cases),indent=2,sort_keys=True)+"\n")
    if retained is not None:
        return proof_io.seen
    print("P245_SECOND_TMEM_RETIRE_FILE_PASS live_setup=1 dealloc_paid=1 empty_query=1 typed_paid=1 paid_fault=1 no_third=1 off_replays=3")


if __name__=="__main__":
    main()
