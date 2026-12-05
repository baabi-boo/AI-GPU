# SPDX-License-Identifier: Apache-2.0
"""Deterministic hand-encoded ordinary records, NOT captured model data. No file or process input."""
from copy import deepcopy
ACTIVE=(5<<37)|(1<<36)
width={'req':659,'snp':83,'reply':592,'grant':592,'mem_req':638,'mem_rsp':571}
words={'req':83,'snp':11,'reply':74,'grant':74,'mem_req':80,'mem_rsp':72,'tx':19,'rx':19,'telemetry':33,'l2_ecc_status':4}
def payload(n):return [[0x1021324354657687,0x2132435465768798,0x32435465768798a9][n]+j*[0x10101,0x10203,0x30102][n] for j in range(8)]
def packed(v,n):return [(v>>(32*i))&0xffffffff for i in range(n)]
def put(d,k,p,x):
    w=width[k];d[k]=packed(x<<(w*p),words[k])
def offer(d,p,i,op):
    put(d,'req',p,(1<<658)|(i<<650)|(op<<639)|(256<<584)|(3<<582))
def snoop(d,p,i,op):
    put(d,'snp',p,(1<<82)|(i<<74)|(op<<49)|(256<<1))
def rsp(d,key,p,i,op,perm,n,dirty=0):
    data=sum(v<<(64*j) for j,v in enumerate(payload(n)))
    put(d,key,p,(1<<591)|(i<<583)|(op<<569)|(perm<<566)|(256<<518)|(data<<6)|(3<<4)|(dirty<<3))
def die(i):return {'clock':0,'reset':0,'die_id':i,'ready':[15]*4,'tx_ready':1,'rx_ready':1,'sb_tx':0,'sb_rx':0,
                     'status':ACTIVE,'mem_req_ready':15,'mem_rsp_ready':15,'dual_die_en':1,'ucie_enable':1,
                     'ucie_retrain_req':0,'repl_policy':0,'scrub_en':0,'qos_cfg':1|(128<<1)|(16<<13)|(1<<21)|(2<<25)|(4<<29)|(8<<33),'noc_alarm':[0,0],
                     **{k:[0]*n for k,n in words.items()}}
def frame(t):
    a,b=die(0),die(1);ack=255 if t<24 else 0; nxt=255 if t<17 else 0
    a['status']|=(nxt<<24)|(ack<<16);b['status']|=ack<<8
    a['telemetry'][0]=2+int(t>=17)
    if t==0: offer(a,1,17,2)
    if t==3: rsp(a,'grant',1,17,4,4,0)
    if 7<=t<13:b['ready'][3]&=~4
    if t==7: offer(b,2,39,2)
    if t==8: snoop(a,1,89,2)
    if t==9: rsp(a,'reply',1,89,7,0,1,1)
    if t in (11,12,13):rsp(b,'grant',2,39,4,4,1)
    if t==16: offer(a,1,65,1)
    if t==17:
        a['tx']=packed((1<<599)|(255<<588)|(1<<49),19);b['rx']=a['tx'].copy()
    if t==20:snoop(b,2,97,1)
    if t==22:rsp(b,'reply',2,97,7,0,2,1);rsp(a,'grant',1,65,1,1,2)
    return {'schema':2,'seq':t,'phase':'measured','edge':t,'settle':'fixed_point','pending':0,'dies':[a,b]}
def row(t,s,vals,phase,done,stable=0):
    train=phase=='training';out={'schema':'ordinary_prelude_v1','phase':phase,'sample':'post_rise','after_reset_edge':t+s,
        'phase_edge':t if train else s,'training_edges':t,'setup_edges':s,'clock':[1,1],'reset':[0,0],'die_id':[0,1],
        'link_status_u64':vals,'ltssm':[(x>>37)&15 for x in vals],'link_up':[bool(x&(1<<36)) for x in vals],
        'result':('trained' if train else 'baseline') if done else 'waiting','next':('setup' if train else 'measured') if done else phase}
    if not train:out.update(raw_setup_seq=s-1,bridge_warm=s,bridge_stable_pre=stable,bridge_started=done)
    return out
def dataset(tr=2,su=4,tail=4):
    fs=[];ss=[row(i,0,([ACTIVE,ACTIVE] if i==tr else [ACTIVE,0]),'training',i==tr) for i in range(1,tr+1)]
    for i in range(su):
        f=frame(-1);f.update(phase='setup',seq=i,edge=i);f['pending']=int(i<su-4);fs.append(f)
        ss.append(row(tr,i+1,[d['status'] for d in f['dies']],'setup',i+1==su,max(0,i-(su-4)+1)))
    for i in range(26+tail):
        f=frame(i); f['seq']=su+i;fs.append(f)
    ms=[{'kind':'store','edge':3,'ep':'0:1','addr':256,'data':payload(1)},{'kind':'store','edge':13,'ep':'1:2','addr':256,'data':payload(2)},{'kind':'phase','edge':15},{'kind':'drain','edge':25},{'kind':'end','edge':25+tail}]
    return fs,ms,ss
def extend(data,after,n):
    fs,ms,ss=deepcopy(data);su=next(i for i,f in enumerate(fs) if f['phase']=='measured');at=su+after
    fs[at+1:at+1]=[deepcopy(fs[at]) for _ in range(n)]
    for i,f in enumerate(fs):f.update(seq=i,edge=i if i<su else i-su)
    for m in ms:
        if m['edge']>after:m['edge']+=n
    return fs,ms,ss


# Tests construct tiny invented fixtures, never read a retained native trace.
import hashlib
import io
import json
from pathlib import Path
import tempfile
from contextlib import redirect_stdout, redirect_stderr
import unittest

import verify


def driver_dataset(tail=4):
    fs, ms, ss = dataset(tail=tail)
    # The generic invented fixture offers B later than this driver's fixed policy.
    # Give it exactly one preceding prearm edge and preserve the later held grant.
    setup = len(ss) - 2
    fs[setup+5]["dies"][1]["req"], fs[setup+7]["dies"][1]["req"] = (
        fs[setup+7]["dies"][1]["req"], fs[setup+5]["dies"][1]["req"]
    )
    for k in (4, 5, 6):
        fs[setup+k]["dies"][1]["ready"][3] &= ~4
    return fs, ms, ss


def file_sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_json(p, value):
    p.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


class VerifierTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.source_policy = Path(__file__).with_name("policy-v2.json")
        self.policy = self.base / "policy.json"
        self.policy.write_bytes(self.source_policy.read_bytes())
        self.trace_dir = self.base / "trace"
        self.trace_dir.mkdir()
        self.capture = self.base / "capture.json"
        self.install_records(driver_dataset())

    def install_records(self, records, pin=True):
        for name, value in zip(verify.TRACE_NAMES, records):
            (self.trace_dir / name).write_text(
                "".join(json.dumps(x, separators=(",", ":"))+"\n" for x in value), encoding="utf-8")
        if pin:
            self.repin()

    def repin(self):
        write_json(self.capture, {
            "trace_artifacts": {n: {"bytes": (self.trace_dir/n).stat().st_size,
                                    "sha256": file_sha(self.trace_dir/n)} for n in verify.TRACE_NAMES},
            # Extra runner metadata is deliberately not interpreted as proof.
            "fictional_claim_of_hardware_pass": True,
        })

    def check(self):
        return verify.validate(self.trace_dir, self.policy, file_sha(self.policy),
                               self.capture, file_sha(self.capture))

    def test_invented_positive_and_policy_scope(self):
        r = self.check()
        self.assertEqual(r["status"], "ACCEPTED_TRACE_ONLY")
        self.assertEqual(r["measured_from_trace"]["measured_edges"], 30)
        self.assertEqual(r["measured_from_trace"]["stall_edges"], [11,12])
        self.assertEqual(r["fixed_driver_observations"],
            dict(preoffer_ready_low_edge=4, first_b_offer=5, b_accepting_grant=13, fixed_tail=4))
        self.assertEqual(r["inferred_contract"]["endpoint_permissions"], {"0:1":"S","1:2":"O"})
        self.assertNotIn("endpoint_permissions",r["measured_from_trace"])
        self.assertEqual(r["original_160_edge_contract"]["historical_result"], "rejected_deadline")
        self.assertFalse(r["original_160_edge_contract"]["reclassified"])
        self.assertNotIn("fictional_claim_of_hardware_pass",r)

    def test_cli_explicit_bindings_and_digests(self):
        args = ["--trace-dir",str(self.trace_dir),"--policy",str(self.policy),
                "--policy-sha256",file_sha(self.policy),"--capture",str(self.capture),
                "--capture-sha256",file_sha(self.capture)]
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(verify.cli(args),0)
        self.assertEqual(json.loads(out.getvalue())["status"],"ACCEPTED_TRACE_ONLY")
        self.assertEqual(err.getvalue(),"")
        args[-1]="0"*64
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(verify.cli(args),1)
        self.assertEqual(out.getvalue(),"")
        self.assertIn("declared digest mismatch",err.getvalue())

    def test_redeclared_different_policy_and_historical_reclassification(self):
        d=json.loads(self.policy.read_bytes())
        d["limits"]["max_final_measured_edge"]=160
        write_json(self.policy,d)
        with self.assertRaisesRegex(ValueError,"policy bounds changed"): self.check()
        d=json.loads(self.source_policy.read_bytes())
        d["prior_not_reclassified"]["original_result"]="accepted"
        write_json(self.policy,d)
        with self.assertRaisesRegex(ValueError,"must remain historical"): self.check()

    def test_equal_length_identity_drift_and_duplicate_json_keys(self):
        p=self.trace_dir/"raw-v2.jsonl"
        a=p.read_bytes(); changed=a.replace(b'"pending":0',b'"pending":1',1)
        self.assertNotEqual(a,changed)
        p.write_bytes(changed)
        with self.assertRaisesRegex(ValueError,"trace digest mismatch"): self.check()
        self.install_records(driver_dataset())
        self.capture.write_text('{"trace_artifacts":0,"trace_artifacts":{}}',encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"duplicate JSON field"): self.check()

    def test_missing_extra_or_relocated_input_never_falls_back(self):
        p=self.trace_dir/"prelude-v1.jsonl"
        sibling=self.base/p.name
        p.rename(sibling)
        with self.assertRaisesRegex(ValueError,"only the three explicit files"): self.check()
        p.symlink_to(sibling)
        with self.assertRaisesRegex(ValueError,"aliased input"): self.check()
        p.unlink()
        sibling.rename(p)
        (self.trace_dir/"prior-capture.json").write_text("{}",encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"only the three explicit files"): self.check()

    def test_missing_final_newline_with_declared_new_hash(self):
        p=self.trace_dir/"markers.jsonl"
        p.write_bytes(p.read_bytes().rstrip(b"\n"))
        self.repin()
        with self.assertRaisesRegex(ValueError,"invalid trace line"): self.check()

    def test_exact_driver_rejects_ready_high_before_offer(self):
        fs,ms,ss=driver_dataset()
        fs[4+4]["dies"][1]["ready"][3]=15
        # Broad v2 still accepts this synthetic change. The exact supplement must not.
        verify.score(fs,ms,ss,verify.POLICY_LIMITS)
        self.install_records((fs,ms,ss))
        with self.assertRaisesRegex(ValueError,"physical response-ready differs"): self.check()

    def test_exact_driver_rejects_five_quiet_edges(self):
        fs,ms,ss=driver_dataset(tail=5)
        verify.score(fs,ms,ss,verify.POLICY_LIMITS)
        self.install_records((fs,ms,ss))
        with self.assertRaisesRegex(ValueError,"fixed native four-edge tail"): self.check()

    def test_changed_held_grant_payload_rejected_after_repin(self):
        fs,ms,ss=driver_dataset()
        off=2*592+6
        fs[4+12]["dies"][1]["grant"][off//32] ^= 1 << (off%32)
        self.install_records((fs,ms,ss))
        with self.assertRaisesRegex(ValueError,"handshake changed under stall"): self.check()


if __name__=="__main__":
    unittest.main()
