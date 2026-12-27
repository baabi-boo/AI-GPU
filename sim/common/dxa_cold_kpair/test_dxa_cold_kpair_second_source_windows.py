# SPDX-License-Identifier: Apache-2.0
"""Independent file-proof runner for paired second-source permission windows."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess

TOP="VX_dxa_v2_guarded_cold_kpair_tile"
SIM=Path("sim/common/dxa_cold_kpair")
ROLE_SHA="18069fc48c17dcc51c1492de76fe66b905925928f312508c0446a00f1d3ede28"
COMPILERS={
    "compile-dxa_cold_kpair_client",
    "compile-dxa_cold_kpair_sim_main",
    "compile-dxa_cold_kpair_sim_runner",
    "compile-dxa_hbm_phy_media",
}
STAGES=COMPILERS | {"verilator-version","product-translate","compile-product-rtl",
                    "model-members","runtime-members","link"}
OPTIONS=("ENABLE_SECOND_SOURCE_WINDOWS","AIGPU_DXA_SECOND_SOURCE_WINDOWS")
EVIDENCE=SIM/"dxa_cold_kpair_second_source_evidence.h"

def need(ok,message):
    if not ok: raise ValueError(message)

def regular(p):
    need(p.is_absolute() and p.resolve(strict=True)==p and p.is_file(),f"not a regular exact input: {p}")
    return p

def sha(p):
    with regular(p).open("rb") as f:
        return file_digest(f,"sha256").hexdigest()

def load(p):
    def pairs(items):
        r=dict(items)
        need(len(items)==len(r),"duplicate JSON receipt field")
        return r
    return json.loads(regular(p).read_bytes(),object_pairs_hook=pairs,
                      parse_constant=lambda x:need(False,"nonfinite JSON field "+x))

def source_ident(source):
    prefix=["git","--no-replace-objects","-c","core.fsmonitor=false","-C",str(source)]
    head=subprocess.check_output([*prefix,"rev-parse","HEAD","HEAD^{tree}"],text=True).splitlines()
    need(len(head)==2 and all(re.fullmatch(r"[0-9a-f]{40}",x) for x in head)
         and not subprocess.check_output([*prefix,"status","--porcelain","--untracked-files=all"]),
         "file proof must run against the exact clean compile source")
    return tuple(head)

def flags(commands,feature,enabled):
    g,d="-G"+feature[0],"-D"+feature[1]
    for stage,run in commands.items():
        got=[x for x in run["argv"] if x.split("=",1)[0] in (g,d)]
        want=[g+"=1'b1"] if enabled and stage=="product-translate" else (
            [d+"=1"] if enabled and stage in COMPILERS else [])
        need(got==want,f"unexpected feature switch for {stage}: {feature[0]}")

def build_receipt(bin_path,record,source,ident,active):
    need(record==bin_path.parent/"build-receipt.json","expected binary and its original adjacent build receipt")
    b=load(record)
    need(bin_path.name=="dxa-cold-kpair-sim" and sha(bin_path)==b["elf_sha256"],
         "build record does not own the supplied binary")
    with bin_path.open("rb") as f:
        need(f.read(4)==b"\x7fELF","expected linked product ELF")
    need((b["source_head"],b["source_tree"])==ident and b.get("second_tmem_lease_retire") is True
         and b.get("second_host_result") is True and b.get("second_result_write_close") is True,
         "build is not the exact fully enabled P245 predecessor configuration")
    need(b.get("second_source_windows",False) is active and
         ("second_source_windows" in b)==active and ("second_source_evidence_header" in b)==active,
         "source-window OFF must have no feature-only receipt keys")
    if active:
        need(b["second_source_evidence_header"]=={str(EVIDENCE):sha(source/EVIDENCE)},
             "missing or changed executable source-proof ABI")
    manifest=source/SIM/"product-rtl.json"
    table=load(manifest); names=[name for name,_ in table]
    need(len(names)==len(set(names))==133 and
         sha256(("\n".join(names)+"\n").encode()).hexdigest()==ROLE_SHA
         and b["ordered_rtl"]==names and b["manifest_sha256"]==sha(manifest),
         "exact 133-role ordered manifest is required")
    opens=b["actual_opens"]
    need(len(opens)==139 and all(opens.get(str(source/name))==digest==sha(source/name)
         for name,digest in table),"actual product-open RTL roles differ from ordered manifest")
    commands=b["commands"]
    need(set(commands)==STAGES and all(c["exit_code"]==0 for c in commands.values()),
         "incomplete or unsuccessful compiled stages")
    for stage,c in commands.items():
        need(c["output_sha256"]==sha(bin_path.parent/(stage+".log")),
             "actual compiled log does not match: "+stage)
    flags(commands,OPTIONS,active)
    flags(commands,("ENABLE_SECOND_TMEM_LEASE_RETIRE","AIGPU_DXA_SECOND_TMEM_LEASE_RETIRE"),True)
    flags(commands,("ENABLE_SECOND_HOST_RESULT","AIGPU_DXA_SECOND_HOST_RESULT"),True)
    args=commands["product-translate"]["argv"]
    need(args[-133:]==[str(source/name) for name in names],
         "actual product translation argv does not match all ordered source roles")
    return b

PREVIOUS_CASES={
    "booked_fault":1, "compiled_off_refuses_retire":1, "compute_cancel":2,
    "control_requires_retire":1, "first_raw_off":0, "first_raw_on":0, "framed":0,
    "late_host_fault":1, "ordinary_off":0, "ordinary_on":0, "p244_pair_off":0,
    "p244_pair_on":0, "raw_first":0, "read_media_error":2, "retired_host":1, "stale_cookie":1,
}
HOST_OFF_CASES={"compiled_off_refuses_retire","first_raw_off","ordinary_off","p244_pair_off"}

def predecessor(file_proof_path,source_off,source_off_receipt,sibling):
    need(file_proof_path==source_off.parent/"file-proof/receipt.json",
         "a bare compiled OFF executable is not a verified predecessor")
    receipt=load(file_proof_path)
    need((receipt["source_head"],receipt["source_tree"])==(sibling["source_head"],sibling["source_tree"])
         and receipt["on_elf_sha256"]==sha(source_off)
         and receipt["on_build_sha256"]==sha(source_off_receipt)
         and set(receipt["cases"])==set(PREVIOUS_CASES),
         "OFF executable has not actually passed the full same-candidate P245 replay")
    host_path=Path(receipt["cases"]["first_raw_off"]["argv"][0])
    host_rec=host_path.parent/"build-receipt.json"
    h=load(host_rec)
    need(host_path!=source_off and sha(host_path)==receipt["off_elf_sha256"]==h["elf_sha256"]
         and sha(host_rec)==receipt["off_build_sha256"]
         and all(h[k]==sibling[k] for k in ("source_head","source_tree","manifest_sha256","ordered_rtl"))
         and "second_source_windows" not in h and "second_tmem_lease_retire" not in h,
         "P245 reference did not use its actual same-candidate host-only predecessor")
    dir=file_proof_path.parent
    for name,row in receipt["cases"].items():
        exe=host_path if name in HOST_OFF_CASES else source_off
        need(type(row["exit_code"]) is int and row["exit_code"]==PREVIOUS_CASES[name]
             and bool(row["argv"]) and row["argv"][0]==str(exe),"unexpected native predecessor case: "+name)
        need(row["stdout_sha256"]==sha(dir/(name+".output")) and row["stderr_sha256"]==sha(dir/(name+".log")),
             "native predecessor raw replay digest differs: "+name)
    return receipt

def bind(binary,receipt,off,off_receipt,source):
    b,b_rec,o,o_rec=(p.resolve(strict=True) for p in (binary,receipt,off,off_receipt))
    ident=source_ident(source)
    a=build_receipt(b,b_rec,source,ident,True)
    d=build_receipt(o,o_rec,source,ident,False)
    keys=("source_head","source_tree","manifest_sha256","ordered_rtl","actual_opens","cpp_roles",
          "second_tmem_evidence_header","second_host_egress_headers")
    need(a["elf_sha256"]!=d["elf_sha256"] and all(a[k]==d[k] for k in keys),
         "ON and OFF must be independently compiled on the identical complete source")
    raw=o.parent/"file-proof/receipt.json"
    prev=predecessor(raw,o,o_rec,d)
    return b,b_rec,o,o_rec,a,d,raw,prev

PREFIX="DXA_COLD_KPAIR_SECOND_SOURCE"
FIELDS={
    "":tuple(("install_cmd install_paid install_held epoch prepare_id source_tag consume handoff "
              "close_cmd close_paid close_held ack closed fault timeout raw_installed raw_revoked "
              "raw_rollback close_phy_reads close_phy_writes close_phy_paid quiet_tail_samples").split()),
    "_CFG":("count","trace"),
    "_GUARD":("count","trace","retired0","retired1","current0","current1"),
    "_FEED":("bytes","hex","last_cycle","terminal_cycle","terminal_status","terminal_tag",
             "terminal_bytes","terminal_corrected"),
    "_PHY":("source_reads","source_writes","source_paid"),
}

def number(text):
    need(re.fullmatch(r"(0|[1-9][0-9]*)",text) is not None,"not a canonical unsigned decimal")
    return int(text)

def source_records(stderr):
    found={}
    for line in stderr.decode("ascii").splitlines():
        if not line.startswith(PREFIX):
            continue
        words=line.split(" ")
        suffix=words[0].removeprefix(PREFIX)
        need(suffix in FIELDS and suffix not in found,"unknown or duplicate second-source audit record")
        pairs=[word.split("=",1) for word in words[1:]]
        need(all(len(pair)==2 and (pair[1] or pair[0] in ("trace","hex")) for pair in pairs),"malformed raw audit field")
        need({p[0] for p in pairs}==set(FIELDS[suffix]) and len(pairs)==len(FIELDS[suffix]),
             "incomplete, unexpected, or duplicate second-source audit fields")
        found[suffix]=dict(pairs)
    need(set(found)==set(FIELDS),"the selected scenario did not produce all exact source audit records")
    return found

def trace_rows(record,width):
    count=number(record["count"])
    if not count:
        need(record["trace"]=="","empty native trace must be explicit")
        return []
    lines=record["trace"].split(",")
    need(len(lines)==count,"native trace count differs from literal events")
    rows=[]
    for line in lines:
        fields=line.split(":")
        need(len(fields)==width,"incorrect native trace tuple size")
        rows.append(tuple(map(number,fields)))
    need(all(r[0]>0 for r in rows) and rows==sorted(rows,key=lambda row:row[0]),
         "backdated or nonpositive actual native event")
    return rows

def exact_cfg(rows):
    """Require two actual installs and two later actual revokes on the same adapters."""
    need(len(rows)==8 and all(r[1] in (0,1) and r[2] in (0,1) and r[3]<256 for r in rows),
         "expected precisely eight real paired CFG events")
    pairs=[]
    for lane in (0,1):
        lane_rows=[r for r in rows if r[1]==lane]
        need(len(lane_rows)==4,"expected four actual CFG edges per stock lane")
        install,pay_install,revoke,pay_revoke=lane_rows
        need(install[0]<pay_install[0]<revoke[0]<pay_revoke[0],"paired CFG paid edge has no owned prior take")
        need(install[2]==revoke[2]==0 and pay_install[2]==pay_revoke[2]==1,
             "native CFG requests and response pays are not distinct")
        need(install[3]==pay_install[3] and revoke[3]==pay_revoke[3]==(install[3]^0x3d),
             "actual same-adapter full-tag echo and disable derivation mismatch")
        need(install[4:]==(0,1,1,0,0x240,0x300,0) and revoke[4:]==(0,0,0,0,0,0,0),
             "native source permission must be READ only and canonical disable")
        need(pay_install[4:]==(0,0,0,0,0,0,1) and pay_revoke[4:]==(1,0,0,0,0,0,4),
             "native CFG response is not exact INSTALLED / REVOKED")
        pairs.append((install,pay_install,revoke,pay_revoke))
    classes=[r[3]&127 for r in (pairs[0][0],pairs[0][2],pairs[1][0],pairs[1][2])]
    need(len(set(classes))==4 and 0 not in classes,"new source install/disable identities alias")
    return (min(p[0][0] for p in pairs),max(p[1][0] for p in pairs),
            min(p[2][0] for p in pairs),max(p[3][0] for p in pairs),classes)

def exact_guard(trace,retired,current,cfg_classes,install_paid,feeder_terminal,revoke_taken,
                *,consume,last_byte,size):
    """Reconstruct the file driver's paid READs from the actual second member."""
    need(install_paid<consume<last_byte<feeder_terminal<revoke_taken and 0<size<=161,
         "invalid paid source interval or extent")
    # Aligned 0x240 base. Full eight-byte requests span eight positions per
    # beat. Each set bit in the 4/2/1-byte remainder needs one final request.
    words,tail=divmod(size,8)
    widths=[8]*words+[n for n in (4,2,1) if tail&n]
    expected=[9+i//8 for i in range(words)]+[9+words//8]*tail.bit_count()
    need(len(trace)==2*len(expected),"incomplete source Guard request/response population")
    # The driver emits lane 0 before lane 1 on the same tick. Distinct
    # lanes can overlap. The stock Guard admits one request per tick.
    need(all(a[:2]<b[:2] for a,b in zip(trace,trace[1:])),
         "repeated or unordered source Guard lane edge")
    need(retired==[{0xd0},{0xd0}],"missing or changed first export reader tags")
    reserved={tag&127 for tags in retired for tag in tags}|set(cfg_classes)
    available=[iter([128+c for c in range(start,128,2) if c not in reserved])
               for start in (2,1)]
    requests=[[],[]]
    issued=[[],[]]
    paid=[[],[]]
    last_payment=0
    prior_by_beat={}
    seen=[set(),set()]
    pending=[None,None]
    takes=[]
    beats=set()
    for cycle,lane,kind,tag,beat in trace:
        need(lane in (0,1) and kind in (0,1) and tag<256,"invalid actual source Guard tuple")
        need(consume<cycle<=last_byte,"source Guard activity outside the consumed byte stream")
        if kind==0:
            need(not takes or takes[-1]<cycle,"multiple admissions on a single stock Guard edge")
            need(pending[lane] is None and tag==next(available[lane],None),
                 "source Guard tag is not the next free parity class or lane is busy")
            requests[lane].append(beat)
            issued[lane].append(cycle)
            pending[lane]=(tag,cycle)
            seen[lane].add(tag)
            takes.append(cycle)
            beats.add(beat)
        else:
            need(beat==0 and pending[lane] is not None and pending[lane][0]==tag and pending[lane][1]<cycle<feeder_terminal,
                 "foreign raw response cannot settle the same lane's previously accepted debt")
            # These two READ ports stay ready. Dispatch, native issue,
            # response selection and payment need at least four edges,
            # even with a same-edge native response. A single native
            # return feeds them. Earlier users of the same beat block
            # dispatch until their native responses have been accepted.
            admitted=pending[lane][1]
            address=requests[lane][-1]
            need(cycle>=admitted+4,"source Guard paid before native issue and selection")
            need(cycle>last_payment,"two stock source Guard payments on one edge")
            if address in prior_by_beat:
                older,settled=prior_by_beat[address]
                need(older<admitted and settled+2<=cycle,"source Guard same-beat dependency violated")
            prior_by_beat[address]=(admitted,cycle)
            last_payment=cycle
            paid[lane].append(cycle)
            pending[lane]=None
    need(all(seen) and pending==[None,None] and seen==current,"source masks are not the complete actual Guard ledger")
    # Allocation alternates. Backpressure can change inter-lane timing.
    need(requests==[expected[::2],expected[1::2]],"wrong per-lane source Guard beat sequence")
    # The guarded window registers a response, then the reader enters
    # RETIRE. Only the descriptor head can load the byte serializer. It
    # cannot be replaced before its last byte, even with no stalls.
    retired_at=[]
    available_at=0
    for i,width in enumerate(widths):
        lane=i%2
        take=issued[lane][i//2]
        # Allocation, child request and window offer are separate edges.
        need(take>=consume+3+i and (i<2 or take>=retired_at[i-2]+3),
             "source Guard request before slot allocation or ordered retirement")
        pop=max(paid[lane][i//2]+2,available_at)
        retired_at.append(pop)
        available_at=pop+width
    need(last_byte>=available_at,"source Guard payments cannot supply the last byte in time")
    return min(takes),beats

def ledger(hex_text):
    need(re.fullmatch(r"[0-9a-f]{64}",hex_text) is not None,"expected one exact 256-bit observed tag mask")
    bits=int(hex_text,16)
    return {x for x in range(256) if (bits>>x)&1}

USAGE=(b"usage: dxa-cold-kpair-sim INPUT.gz\n"
       b"   or: dxa-cold-kpair-sim --binary-result INPUT.gz\n"
       b"selectable profile: --codec gzip|lz4|snappy; raw codecs require --expected-crc32 HEX\n")

def older_record(stderr,name,required=True):
    prefix="DXA_COLD_KPAIR_"+name+" "
    rows=[line.removeprefix(prefix) for line in stderr.decode("ascii").splitlines() if line.startswith(prefix)]
    need(len(rows)==1 if required else len(rows)<=1,"missing or duplicate inherited "+name+" audit")
    if not rows:
        return {}
    p=[x.split("=",1) for x in rows[0].split(" ")]
    need(all(len(v)==2 for v in p) and len({v[0] for v in p})==len(p),"ambiguous inherited "+name)
    return dict(p)

def feed_bytes(feed,raw):
    h=feed["hex"]
    need(len(h)%2==0 and re.fullmatch(r"[0-9a-f]*",h) is not None,"invalid exact feeder hex")
    res=bytes.fromhex(h)
    need(len(res)==number(feed["bytes"]) and raw.startswith(res),
         "observed feeder data does not match the authorized source bytes")
    return res

def source_phy_counts(found,guard_count):
    p={k:number(v) for k,v in found["_PHY"].items()}
    need(p["source_reads"]>0 and 2*p["source_reads"]==guard_count and p["source_reads"]==p["source_paid"] and p["source_writes"]==0,
         "real source PHY traffic must be paid and read-only")
    return p

def file_cfg_schedule(s, rows, *, failed, cycles):
    """The file driver imposes a particular order on otherwise independently stalled lanes."""
    # Both idle ports take the registered requests together. The driver stalls
    # each head twice, then holds the combined report for eleven cycles. It
    # pays in reverse order during close. No input bytes travel on these edges.
    expected=[]
    for phase, first in (("install", 0), ("close", 1)):
        if failed and phase == "close":
            break
        start=s[phase+"_cmd"]
        need(start>0 and s[phase+"_held"]==11 and s[phase+"_paid"]==start+19,
             "file driver CFG command, stalls or combined payment differ")
        for delta,lane,kind in ((1,0,0),(1,1,0),(4,first,1),(7,1-first,1)):
            # The first free install pair follows the earlier 0x9d/0xa0 grant.
            tag=(0xa1,0xc1)[lane] ^ (0x3d if phase=="close" else 0)
            expected.append((start+delta,lane,kind,tag))
    need([row[:4] for row in rows]==expected, "file driver CFG lane, tag or edge differs")
    if failed:
        need(s["close_held"]==s["quiet_tail_samples"]==s["fault"]==s["timeout"]==0,
             "file driver reported source close activity or a fault before the result read error")
    else:
        need(s["ack"]==s["close_paid"]+2 and cycles==s["ack"]+4,
             "file driver close ACK or final quiet edges differ")

def clean_evidence(stderr,source_bytes,exact_stock_trace):
    found=source_records(stderr)
    s={k:number(v) for k,v in found[""].items()}
    cfg=trace_rows(found["_CFG"],11)
    begin,installed,revoke,revoked,classes=exact_cfg(cfg)
    file_cfg_schedule(s,cfg,failed=False,cycles=number(older_record(stderr,"SIM")["cycles"]))
    q=found["_GUARD"]
    retired=[ledger(q["retired"+str(i)]) for i in (0,1)]
    current=[ledger(q["current"+str(i)]) for i in (0,1)]
    need(any(retired),"earlier real source tag history is missing")
    need(not (set(classes)&{tag&127 for tags in retired for tag in tags}),"native CFG aliases the real prior source tags")
    feed=found["_FEED"]
    last,terminal=(number(feed[k]) for k in ("last_cycle","terminal_cycle"))
    first_guard,beats=exact_guard(trace_rows(q,5),retired,current,classes,installed,terminal,revoke,
                                  consume=s["consume"],last_byte=last,size=len(source_bytes))
    need(beats==set(range(9,9+(len(source_bytes)+63)//64)),"actual native source beats do not cover the exact requested span")
    need(feed_bytes(feed,source_bytes)==source_bytes and number(feed["terminal_bytes"])==len(source_bytes)
         and number(feed["terminal_status"])==number(feed["terminal_corrected"])==0
         and number(feed["terminal_tag"])==s["source_tag"],
         "clean terminal must deliver the byte-exact input and its accepted tag")
    t=older_record(stderr,"SECOND_TMEM_STOCK")
    legacy=older_record(stderr,"SECOND_TMEM_LEASE_RETIRE")
    native=exact_stock_trace(t["retire"],True)
    need(t["lower_status"]=="0" and t["lower_stock_seen"]=="3" and legacy["reuse"]=="1"
         and legacy["stock_empty"]=="1" and legacy["epoch"]==str(s["epoch"])
         and legacy["prepare_id"]==str(s["prepare_id"]),
         "paired source close requires healthy paid P245 scope and real native empty QUERY")
    need(0<s["install_cmd"]<=begin<installed<s["install_paid"]<s["consume"]<first_guard
         <=last<terminal<s["handoff"]<number(t["retire_cmd_cycle"])<native[0]
         <native[3]<number(t["lower_paid_cycle"])<number(t["public_paid_cycle"])<number(t["reuse_cycle"])
         <s["close_cmd"]<=revoke<revoked<s["close_paid"]<s["ack"],
         "hardware source/TMEM transitions are not independently ordered actual payments")
    for k,v in {"install_held":11,"close_held":11,"raw_installed":3,"raw_revoked":3,"raw_rollback":0,
                "closed":1,"timeout":0,"fault":0,"quiet_tail_samples":4,
                "close_phy_reads":0,"close_phy_writes":0,"close_phy_paid":0}.items():
        need(s[k]==v,"clean source scope mismatch: "+k)
    return dict(summary=s,cfg_count=len(cfg),guard_count=number(q["count"]),source_bytes=len(source_bytes),phy=source_phy_counts(found,number(q["count"])))

def read_media_evidence(stderr,source_bytes):
    """The existing ordinary result-read media error must not masquerade as source retirement."""
    found=source_records(stderr)
    s={k:number(v) for k,v in found[""].items()}
    cfg=trace_rows(found["_CFG"],11)
    need(len(cfg)==4,"failed result read must only contain the two earlier stock source installs")
    file_cfg_schedule(s,cfg,failed=True,cycles=None)
    classes=[]
    paid=[]
    for lane in (0,1):
        rows=[r for r in cfg if r[1]==lane]
        need(len(rows)==2 and rows[0][2]==0 and rows[1][2]==1 and rows[0][3]==rows[1][3]
             and rows[0][4:]==(0,1,1,0,0x240,0x300,0)
             and rows[1][4:]==(0,0,0,0,0,0,1)
             and 0<s["install_cmd"]<=rows[0][0]<rows[1][0]<s["install_paid"]<s["consume"],
             "failed result read must follow actual prior paired source installation")
        classes.extend((rows[0][3]&127,(rows[0][3]^0x3d)&127))
        paid.append(rows[1][0])
    need(len(set(classes))==4 and 0 not in classes,"aliased earlier permission identities")
    need(s["raw_installed"]==3 and all(s[n]==0 for n in
         ("close_cmd","close_paid","ack","closed","raw_revoked","raw_rollback",
          "close_phy_reads","close_phy_writes","close_phy_paid")),"ordinary failed read produced a false source close")
    f=found["_FEED"]
    last,terminal=(number(f[k]) for k in ("last_cycle","terminal_cycle"))
    need(feed_bytes(f,source_bytes)==source_bytes and number(f["terminal_bytes"])==len(source_bytes)
         and number(f["terminal_status"])==number(f["terminal_corrected"])==0
         and number(f["terminal_tag"])==s["source_tag"] and s["consume"]<last<terminal,
         "actual second source must succeed before the later independent result media failure")
    q=found["_GUARD"]
    retired=[ledger(q["retired"+str(i)]) for i in (0,1)]
    current=[ledger(q["current"+str(i)]) for i in (0,1)]
    need(any(retired) and not (set(classes)&{tag&127 for tags in retired for tag in tags}),
         "missing or conflicting earlier source tags")
    _,beats=exact_guard(trace_rows(q,5),retired,current,classes,max(paid),terminal,1<<64,
                        consume=s["consume"],last_byte=last,size=len(source_bytes))
    need(beats==set(range(9,9+(len(source_bytes)+63)//64)),"actual native source beats do not cover the exact requested span")
    t=older_record(stderr,"SECOND_TMEM_STOCK")
    retire=older_record(stderr,"SECOND_TMEM_LEASE_RETIRE")
    verify=older_record(stderr,"SECOND_RESULT_VERIFY")
    need(verify["read_status"]=="5" and all(t[k]=="0" for k in
         ("second_host_cycle","retire_cmd_cycle","lower_paid_cycle","public_paid_cycle","reuse_cycle"))
         and retire["paid"]==retire["reuse"]=="0","result media error must not authorize clean retirement")
    return dict(summary=s,source_bytes=len(source_bytes),result_read_status=5,phy=source_phy_counts(found,number(q["count"])))

def main(argv=None, *, retained=None):
    import argparse
    import runpy
    p=argparse.ArgumentParser(description=__doc__)
    for role in ("binary","build-receipt","source-off-binary","source-off-build-receipt","output"):
        p.add_argument("--"+role,type=Path,required=True)
    args=p.parse_args(argv)
    home=Path(__file__).resolve().parent
    source=home.parents[2]
    on,on_rec,off,off_rec,a,b,ref,proof=bind(args.binary,args.build_receipt,args.source_off_binary,
                                           args.source_off_build_receipt,source)
    old=runpy.run_path(str(home/"test_dxa_cold_kpair_second_tmem_lease_retire.py"))
    host=runpy.run_path(str(home/"test_dxa_cold_kpair_second_host_result.py"))
    need(host["verify_build"](on,on_rec,True,sha,home,second_tmem=True,second_source=True)==a
         and host["verify_build"](off,off_rec,True,sha,home,second_tmem=True)==b,
         "the same exact build must satisfy independent inherited checker provenance")
    out=args.output.absolute()
    proof_io = runpy.run_path(str(Path(__file__).with_name("cold_pair_file_proof.py")))["FileProof"](out, retained)
    reference_first,reference_second=(ref.parent/name for name in ("first.input","second.input"))
    need(regular(out.parent/"build-receipt.json")==on_rec,"file proof must be adjacent to its own build receipt")
    fixtures={}
    for name,pre,key in (("first.input",reference_first,"first_input_sha256"),
                         ("second.input",reference_second,"second_input_sha256")):
        need(sha(pre)==proof[key],"same-candidate predecessor inputs changed")
        file=out/name
        proof_io.put(file, pre.read_bytes())
        fixtures[str(pre)]=str(file)

    seen={}
    def replay(case,exe,old_case,needed,extra=()):
        old_args=[fixtures.get(v,v) for v in proof["cases"][old_case]["argv"][1:]]
        argv=[str(exe),*old_args[:-1],*extra,old_args[-1]]
        r = proof_io.invoke(case, argv)
        x,y=out/(case+".output"),out/(case+".log")
        need(r.returncode==needed and (needed==0 or not r.stdout),case+": wrong exit or failure output")
        seen[case]=dict(argv=argv,exit_code=r.returncode,stdout_sha256=sha(x),stderr_sha256=sha(y))
        return r

    for name,old_case in (("ordinary_first","ordinary_on"),("raw_first","first_raw_on")):
        a_first=replay(name+"_on",on,old_case,0)
        d_first=replay(name+"_off",off,old_case,0)
        want=((ref.parent/(old_case+".output")).read_bytes(),(ref.parent/(old_case+".log")).read_bytes())
        need((a_first.stdout,a_first.stderr)==(d_first.stdout,d_first.stderr)==want,
             "compile-option changed an ordinary first-only path")
        if name=="raw_first":
            need(len(a_first.stdout)==64,"ordinary first raw packet size changed")
    active=("--second-source-windows",)
    raw_cases={}
    second_content=regular(reference_second).read_bytes()
    for label,old_case,size in (("paired_frame","framed",200),("first_raw_with_pair","raw_first",64)):
        paid=replay(label,on,old_case,0,active)
        want=(ref.parent/(old_case+".output")).read_bytes()
        need(len(paid.stdout)==len(want)==size and paid.stdout==want,
             "source permission changed the original paid wire-format bytes")
        if size==200:
            need(paid.stdout.startswith(b"DXARSLT1"),"not the original versioned paired frame")
        raw_cases[label]=clean_evidence(paid.stderr,second_content,old["exact_stock_trace"])

    fail=replay("result_read_media_error",on,"read_media_error",2,active)
    raw_cases["result_read_media_error"]=read_media_evidence(fail.stderr,second_content)
    denied=replay("compiled_off_refuses_source_windows",off,"framed",1,active)
    need(denied.stderr==USAGE,"OFF executable did not report the original exact unsupported CLI usage")
    proof_io.receipt(json.dumps(dict(
        source_head=a["source_head"],source_tree=a["source_tree"],manifest_sha256=a["manifest_sha256"],
        on_elf_sha256=sha(on),off_elf_sha256=sha(off),on_build_sha256=sha(on_rec),off_build_sha256=sha(off_rec),
        predecessor_file_proof_sha256=sha(ref),first_input_sha256=sha(out/"first.input"),
        second_input_sha256=sha(out/"second.input"),cases=seen,actual_source_evidence=raw_cases),
        indent=2,sort_keys=True)+"\n")
    if retained is not None:
        return proof_io.seen
    print("P246_SECOND_SOURCE_WINDOWS_FILE_PASS real_install_lanes=2 real_revoke_lanes=2 read_media_error_preserved=1 raw_bytes=64 frame_bytes=200")

if __name__=="__main__":
    main()
