#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify one explicitly hash-pinned ordinary directed trace. No model or launcher.

The pure v2 normalizer, configuration/phase oracle, prelude check and fixed
driver supplement are derived from the reviewed fixture. This executable has
no attempt discovery or implicit source of trace, capture, or policy data.
"""
from collections import defaultdict
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path
import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys


def need(ok, message):
    if not ok:
        raise ValueError(message)




A, B = "0:1", "1:2"             # physical die:port; never inferred from response ID
ADDR, MASK, POST_DRAIN = 0x100, 3, 4
# Fixed expected uint64 lanes. Never derived from a response or snoop.
P0 = tuple(0x1021324354657687 + 0x10101*i for i in range(8))
P1 = tuple(0x2132435465768798 + 0x10203*i for i in range(8))
P2 = tuple(0x32435465768798a9 + 0x30102*i for i in range(8))
OPS = [(A, 17, 'GetM', 'M', P0), (B, 39, 'GetM', 'M', P1),
       (A, 65, 'GetS', 'S', P2)]
class Reject(ValueError): pass
def require(cond, why):
    if not cond: raise Reject(why)
def check(events, bound):
    """Accept edge-sorted events. Allow coincident accepted snoop reply and grant."""
    req = 0
    perms = {A:'I',B:'I'}
    stores = []
    outstanding = snp = None
    answered = False
    stalls = []
    link = []
    drain = epoch = None
    last = -1
    order = {'alarm':-2,'phase':-1,'req':0,'snoop':1,'reply':2,'stall':3,'grant':4,'store':5,
             'wire':6,'drain':7,'end':8}
    require(all(e['edge'] >= 0 and e['kind'] in order for e in events),'encoding')
    require(all(x['edge']<=y['edge'] for x,y in zip(events,events[1:])),'time')
    ticks = sorted(events,key=lambda e:(e['edge'],order[e['kind']]))
    for n,e in enumerate(ticks):
        t,k=e['edge'],e['kind']
        if last<0: last=t
        require(t-last<=bound,'deadline')
        require(t<=bound,'deadline')
        if drain is not None: require(k=='end','post-drain traffic')
        if k in ('req','snoop','reply','stall','grant','store'):
            require(e['addr']==ADDR,'address')
        if k in ('req','reply','stall','grant'):
            require(e['mask']==MASK and not e['poison'],'mask or poison')
        if k in ('reply','stall','grant'):
            require(not e['ue'],'uncorrectable')
        if k=='alarm':
            raise Reject('observed fatal or progress alarm')
        if k=='phase':
            require(req==2 and outstanding is None and len(stores)==2 and epoch is None,'phase boundary')
            require(e['empty'] and not e['fatal'] and e['rx_expected']==e['tx_ack']==e['tx_next'],'phase not quiescent')
            epoch=e['tx_next']
        elif k=='req':
            require(req<len(OPS) and outstanding is None,'unexpected request')
            ep,rid,op,_,_=OPS[req]
            require((e['ep'],e['id'],e['op'])==(ep,rid,op),'request match')
            require(len(stores)==req,'store before next request')
            if req==2: require(epoch is not None,'missing phase boundary')
            outstanding=req; req+=1; snp=None; answered=False
        elif k=='snoop':
            require(outstanding in (1,2) and snp is None,'unexpected snoop')
            owner,op=(A,'Unique') if outstanding==1 else (B,'Shared')
            require(e['ep']==owner and e['op']==op and perms[owner]=='M','snoop match')
            snp=(owner,e['id'])
            perms[owner]='I' if op=='Unique' else 'O'
        elif k=='reply':
            require(snp==(e['ep'],e['id']) and not answered,'snoop reply match')
            data=P1 if outstanding==1 else P2
            require(e['op']=='SnpHitM' and e['dirty'] and tuple(e['data'])==data,'dirty reply')
            answered=True
        elif k in ('stall','grant'):
            require(outstanding is not None,'extra grant')
            ep,rid,_,perm,data=OPS[outstanding]
            require((e['ep'],e['id'],e['op'],e['perm'])==(ep,rid,'Data'+perm,perm),'grant match')
            require(tuple(e['data'])==data,'grant bytes')
            if k=='stall':
                require(outstanding==1,'unexpected stall')
                stalls.append(t)
                continue
            require(outstanding==0 or answered,'grant before snoop reply')
            if outstanding==1:
                require(len(stalls)>=2 and stalls==list(range(stalls[0],t)),'unstable or missing stall')
            require(perms[B if ep==A else A] != 'M','other writer')
            perms[ep]=perm; outstanding=None
        elif k=='store':
            require(len(stores)<2 and outstanding is None and req==len(stores)+1,'store order')
            ep,pattern=((A,P1),(B,P2))[len(stores)]
            require(e['ep']==ep and perms[ep]=='M' and tuple(e['data'])==pattern,'store ownership or data')
            stores.append(ep)
        elif k=='wire':
            require(req==3,'outside retry phase')
            link.append((e['event'],e['seq'],e['direction']))
        elif k=='drain':
            require(req==3 and outstanding is None and perms=={A:'S',B:'O'},'not complete')
            require(e['empty'] and not e['fatal'] and e['tx_ack']==e['tx_next']==e['rx_expected'],'link not drained')
            require(e['remote_request_observed'],'not remote')
            require(tuple(e['deltas'])==(0,0,0,0),'retry counters')
            q=e['fresh_seq']
            require(q==epoch and 0 < ((e['tx_next']-q)&255) < 128,'fresh sequence not retired')
            wanted=[('fresh',q,'0>1')]
            require(link==wanted,'phase wire attribution')
            drain=t
        elif k=='end':
            require(n==len(ticks)-1 and drain is not None and t>=drain+POST_DRAIN,'end window')
        last=t
    require(bool(ticks) and ticks[-1]['kind']=='end','missing end')
    return tuple(perms[e] for e in (A,B))


def bits(x,off,n=1): return (x>>off)&((1<<n)-1)
def packed(words,n):
    need(len(words)==(n+31)//32 and all(type(x)==int and 0<=x<1<<32 for x in words),'packed width/value')
    return sum(w<<(32*i) for i,w in enumerate(words))&((1<<n)-1)
def event(edge,kind,**kwargs): return dict(edge=edge,kind=kind,**kwargs)
def rows(frames,markers):
    by=defaultdict(list)
    for m in markers:
        k=m['kind']; need(k in ('store','phase','drain','end'),'unexpected driver marker')
        need(set(m)==({'kind','edge','ep','addr','data'} if k=='store' else {'kind','edge'}),'marker claims a measured fact')
        by[m['edge']].append(m)
    events=[]; hold={}; base=None; q=None; fresh=False; ended=False; drained=False; saw_remote_req=False
    for t,f in enumerate(frames):
        need(f['schema']==1 and f['edge']==t and not ended and len(f['dies'])==2,'missing/repeated/extra edge')
        ds=f['dies']; marks=by.pop(t,[])
        def add(k,**v): events.append(event(t,k,**v))
        st=[d['status'] for d in ds]
        # d0 is the forward sender, d1 its receiver; check *both* directions at boundaries.
        nexts=[bits(z,24,8) for z in st]; acks=[bits(z,16,8) for z in st]; exps=[bits(z,8,8) for z in st]
        healthy=all(bits(z,36) and bits(z,37,4)==5 and not bits(z,35) and not bits(z,32) for z in st)
        fatal=not healthy or any(any(d['noc_alarm']) for d in ds)
        if fatal: add('alarm')
        counts=[ds[1]['telemetry'][9],ds[1]['telemetry'][8],ds[0]['telemetry'][7],ds[0]['telemetry'][6]]
        remote=ds[0]['telemetry'][0]
        quiescent = f['pending']==0 and healthy and all(not bits(z,0,8) and not bits(z,34) for z in st) and all(acks[i]==nexts[i]==exps[1-i] for i in (0,1))
        for m in marks:
            if m['kind']=='phase':
                need(base is None,'duplicate phase')
                base=(counts,remote); q=nexts[0]
                add('phase',empty=quiescent,fatal=fatal,tx_ack=acks[0],tx_next=q,rx_expected=exps[1])
        for di,d in enumerate(ds):
            need(d['die_id']==di and d['clock']==d['reset']==0,'wrong observation edge/die')
            for ci,(ch,w) in enumerate((('req',659),('snp',83),('reply',592),('grant',592))):
                bus=packed(d[ch],4*w); rd=d['ready'][ci]
                for p in range(4):
                    x=bits(bus,p*w,w); valid=bits(x,w-1); ep=f'{di}:{p}'; r=bits(rd,p)
                    key=(di,p,ch)
                    if key in hold:
                        need(valid and x==hold[key], f'handshake changed under stall: {key}')
                        if r: del hold[key]
                    elif valid and not r: hold[key]=x
                    if not valid or (not r and ch!='grant'): continue
                    if ch=='req':
                        op={1:'GetS',2:'GetM'}.get(bits(x,639,5),'Other')
                        a=bits(x,584,48); id_=bits(x,650,8)
                        add('req',ep=ep,id=id_,op=op,addr=a,mask=bits(x,582,2),poison=bool(x&1))
                        if base and di==0 and p==1 and op=='GetS' and id_==65 and a==0x100: saw_remote_req=True
                    elif ch=='snp':
                        add('snoop',ep=ep,id=bits(x,74,8),op={1:'Shared',2:'Unique'}.get(bits(x,49,4),'Other'),addr=bits(x,1,48))
                    else:
                        op={1:'DataS',4:'DataM',7:'SnpHitM'}.get(bits(x,569,4),'Other')
                        add(ch if r else 'stall',ep=ep,id=bits(x,583,8),op=op,addr=bits(x,518,48),mask=bits(x,4,2),
                            perm={1:'S',4:'M'}.get(bits(x,566,3),'Other'),dirty=bool(bits(x,3)),ue=bool(bits(x,1)),poison=bool(x&1),
                            data=[bits(x,6+64*j,64) for j in range(8)])
            wire=packed(d['tx'],600); other=ds[1-di]
            need(wire==packed(other['rx'],600) and d['tx_ready']==other['rx_ready'],'inconsistent crosswire sample')
            if q is None or not (d['tx_ready'] and bits(wire,599) and not bits(wire,598) and bits(wire,49)): continue
            nak=bits(wire,596); data=not bits(wire,48) # valid non-idle SOP&&!EOP is data, including piggyback ACK
            if di==0 and data and bits(wire,588,8)==q:
                add('wire',event=('replay' if fresh else 'fresh'),seq=q,direction='0>1')
                fresh=True
            if di==1 and nak and bits(wire,580,8)==q: add('wire',event='nak',seq=q,direction='1>0')
            if drained and data: raise ValueError('data after drain')
        for m in marks:
            k=m['kind']
            if k=='store': events.append(dict(m)) # actual L1 fixture action, not a DUT signal
            if k=='drain':
                need(base is not None and not drained and not hold,'invalid drain')
                add('drain',empty=quiescent,fatal=fatal,tx_ack=acks[0],tx_next=nexts[0],rx_expected=exps[1],fresh_seq=q,
                    deltas=[(v-u)&0xffffffff for u,v in zip(base[0],counts)],
                    remote_request_observed=saw_remote_req and ((remote-base[1])&0xffffffff)==1)
                drained=True
            if k=='end':
                need(not hold and drained,'end while stalled or not drained'); add('end'); ended=True
    need(not by and ended,'missing end or unconsumed markers')
    return events


BUS = {'req': (83,659), 'snp': (11,83), 'reply': (74,592), 'grant': (74,592),
       'mem_req': (80,638), 'mem_rsp': (72,571)}
WIDE = {**{k:n for k,(n,_) in BUS.items()},'tx':19,'rx':19,'telemetry':33,'l2_ecc_status':4}
SCALAR = {'clock':1,'reset':1,'die_id':1,'tx_ready':1,'rx_ready':1,'sb_tx':26,'sb_rx':26,
          'status':41,'mem_req_ready':4,'mem_rsp_ready':4,'dual_die_en':1,'ucie_enable':1,
          'ucie_retrain_req':1,'repl_policy':2,'scrub_en':1,'qos_cfg':37}
V1 = ('clock','reset','die_id','ready','req','snp','reply','grant','tx','rx','tx_ready','rx_ready',
      'status','telemetry','noc_alarm')

def uint(v, width):
    return type(v) is int and 0 <= v < 1 << width
def vec(x, n, width):
    return isinstance(x,list) and len(x)==n and all(uint(v,width) for v in x)
def _word_slice(words, off, width=1):
    end=(off+width-1)//32
    return (sum(words[i]<<(32*(i-off//32)) for i in range(off//32,end+1))>>(off%32)) & ((1<<width)-1)

@dataclass(frozen=True)
class View:
    settled: bool
    crosswire: bool
    reset: bool
    alarm: bool
    idle: bool | None     # None means not a valid observation phase, not a pass
    stamp: tuple[int,...]
    presented: tuple[tuple[int,int,str],...]  # (die, port, ordinary channel)
    grants: tuple[tuple[int,int],...]         # physical ready/valid grants

def inspect(f):
    need(f.get('schema')==2 and all(uint(f.get(k),64) for k in ('seq','edge','pending')), 'v2 row identity')
    need(f.get('phase') in ('setup','measured') and f.get('settle') in ('fixed_point','pass_limit','not_low_or_distinct'), 'phase/settle')
    ds=f.get('dies'); need(isinstance(ds,list) and len(ds)==2,'need two raw endpoints')
    for d in ds:
        need(all(uint(d.get(k),width) for k,width in SCALAR.items()),'missing/out-of-range scalar')
        need(all(vec(d.get(k),n,32) for k,n in WIDE.items()) and vec(d.get('ready'),4,4) and vec(d.get('noc_alarm'),2,1),'missing/truncated raw words')
    crosswire=all(d['sb_tx']==ds[1-i]['sb_rx'] and d['tx_ready']==ds[1-i]['rx_ready'] and d['tx']==ds[1-i]['rx'] for i,d in enumerate(ds))
    # The reported low-clock fixed point itself must also agree with raw clock, die and crosswire data.
    settled=(f['settle']=='fixed_point' and crosswire and all(d['clock']==0 and d['die_id']==i for i,d in enumerate(ds)))
    cursors=[tuple((d['status']>>k)&255 for k in (24,16,8)) for d in ds]
    active=[]; presented=[]; grants=[]; stamp=[]; link_idle=True
    for i,d in enumerate(ds):
        z=d['status']; nxt,ack,exp=cursors[i]
        active.append(((z>>37)&15)==5 and bool((z>>36)&1) and not ((z>>35)&1) and not ((z>>32)&1))
        link_idle &= not ((z>>34)&1) and not (z&255) and nxt==ack==cursors[1-i][2]
        link_idle &= not _word_slice(d['tx'],599) or bool(_word_slice(d['tx'],598))
        stamp.extend((nxt,ack,exp,*(d['telemetry'][t] for t in (0,6,7,8,9))))
        for k,(_,width) in BUS.items():
            for p in range(4):
                if _word_slice(d[k],(p+1)*width-1):
                    presented.append((i,p,k))
                    if k=='grant' and (d['ready'][3]>>p)&1: grants.append((i,p))
    idle=bool(not f['pending'] and all(active) and link_idle and not presented) if settled else None
    return View(settled,crosswire,any(d['reset'] for d in ds),
                not all(active) or any(any(d['noc_alarm']) for d in ds),idle,tuple(stamp),tuple(presented),tuple(grants))



@dataclass(frozen=True)
class Budget:
    # Proposed test policy, in sampled rising edges, not performance requirements.
    first_store:int=600
    second_store:int=600
    pre_phase:int=220
    final_read:int=600
    drain:int=220
    quiet_min:int=4
    quiet_max:int=8
    @property
    def total(self):
        return sum((self.first_store,self.second_store,self.pre_phase,
                    self.final_read,self.drain,self.quiet_max))
def expect(v,msg):
    if not v: raise ValueError(msg)
def policy(events,b):
    # Deliberately do not feed the default synthetic bound=128 to a real trace.
    final=check(events,bound=b.total)
    def select(kind):
        return [e['edge'] for e in events if e['kind']==kind]
    stores=select('store'); phase,=select('phase'); end,=select('end'); drain,=select('drain')
    rg=select('grant'); eq=select('req')
    # Each driver step is closed before advancing the next one. The live fixture
    # must install P1/P2 in its actual L1 state before publishing the matching marker.
    stage=[(0,stores[0],b.first_store),(stores[0],stores[1],b.second_store),
           (stores[1],phase,b.pre_phase),(phase,rg[2],b.final_read),
           (rg[2],drain,b.drain),(drain,end,b.quiet_max)]
    for i,(start,stop,cap) in enumerate(stage):
        expect(0<=stop-start<=cap,f'phase {i} budget')
    expect(eq[0]<rg[0]<=stores[0]<eq[1]<rg[1]<=stores[1]<phase<eq[2]<rg[2]<drain,'action boundary')
    expect(end-drain>=b.quiet_min,'insufficient tail')
    return final

def prearm_check(frames,events):
    # This can check first B request OFFER onward. Queue-mutation time is driver-only.
    first=next(f['edge'] for f in frames if bits(packed(f['dies'][1]['req'],2636),2*659+658))
    stalls=[e['edge'] for e in events if e['kind']=='stall']
    grant=next(e['edge'] for e in events if e['kind']=='grant' and e['ep']=='1:2')
    expect(len(stalls)==2 and stalls==[grant-2,grant-1],'not two real held edges')
    expect(all(not bits(frames[i]['dies'][1]['ready'][3],2) for i in range(first,grant)),'B ready not prearmed')
    expect(bits(frames[grant]['dies'][1]['ready'][3],2),'no release')
    return True



def integer(v,lo,hi): return type(v) is int and lo<=v<=hi
def prelude(items,setup,lim):
    tr=su=stable=0; trained=begun=False; last=None
    for i,r in enumerate(items):
        common={'schema','phase','sample','after_reset_edge','phase_edge','training_edges','setup_edges','clock','reset','die_id','link_status_u64','ltssm','link_up','result','next'}
        extra={'raw_setup_seq','bridge_warm','bridge_stable_pre','bridge_started'} if trained else set()
        need(set(r)==common|extra and not begun,'prelude fields or extra after baseline')
        need(r['schema']=='ordinary_prelude_v1' and r['sample']=='post_rise','prelude sample phase')
        for k in ('after_reset_edge','phase_edge','training_edges','setup_edges'):
            need(integer(r[k],0,lim['training_edges']+lim['setup_edges']),'prelude integer')
        need(r['after_reset_edge']==i+1,'post-reset physical rise alignment')
        for k,v in [('clock',[1,1]),('reset',[0,0]),('die_id',[0,1])]:
            need(isinstance(r[k],list) and all(type(x) is int for x in r[k]) and r[k]==v,'wrong physical pin '+k)
        status=r['link_status_u64']; up=r['link_up']; lt=r['ltssm']
        need(isinstance(status,list) and len(status)==2 and all(integer(x,0,(1<<41)-1) for x in status),'truncated/invalid public link status')
        need(isinstance(up,list) and len(up)==2 and all(type(x) is bool for x in up) and up==[bool((x>>36)&1) for x in status],'decoded link_up')
        need(isinstance(lt,list) and len(lt)==2 and all(type(x) is int for x in lt) and lt==[(x>>37)&15 for x in status],'decoded LTSSM')
        if not trained:
            tr+=1; need(r['phase']=='training' and tr<=lim['training_edges'] and r['phase_edge']==tr,'training deadline/order')
            trained=all(up) and lt==[5,5]
            expected=('trained','setup') if trained else ('waiting','training')
        else:
            su+=1; need(r['phase']=='setup' and su<=lim['setup_edges'] and r['phase_edge']==su and su<=len(setup),'setup deadline/order')
            raw=setup[su-1]; need(raw['phase']=='setup' and raw['seq']==raw['edge']==su-1,'prelude/raw sequence')
            v=inspect(raw); need(v.settled and not(v.reset or v.alarm or v.grants),'invalid pre-rise setup')
            stable=(stable+1 if stable and last==v.stamp else 1) if v.idle else 0; last=v.stamp
            need(all(type(r[k]) is int for k in ['raw_setup_seq','bridge_warm','bridge_stable_pre']) and
                 (r['raw_setup_seq'],r['bridge_warm'],r['bridge_stable_pre'])==(su-1,su,stable),'setup stability/readback mismatches raw pins')
            begun=stable==4; need(type(r['bridge_started']) is bool and r['bridge_started']==begun,'first stable baseline edge')
            expected=('baseline','measured') if begun else ('waiting','setup')
        need((r['training_edges'],r['setup_edges'])==(tr,su) and (r['result'],r['next'])==expected,'prelude counts/transition mismatch')
    need(trained and begun and su==len(setup),'incomplete/extra setup or training sidecar');return tr,su
def score(frames,marks,side,lim):
    qos=1|(128<<1)|(16<<13)|(1<<21)|(2<<25)|(4<<29)|(8<<33)
    for seq,f in enumerate(frames):
        for d in f['dies']:
            need((d.get('dual_die_en'),d.get('ucie_enable'),d.get('ucie_retrain_req'),d.get('repl_policy'),d.get('scrub_en'),d.get('qos_cfg'))==(1,1,0,0,0,qos),'ordinary fixed configuration changed')
        need(type(f.get('seq')) is int and f['seq']==seq,'missing raw sequence')
    setup=[]; measured=[]
    for f in frames:
        if f['phase']=='setup' and not measured: setup.append(f)
        else:
            need(f['phase']=='measured' and f['edge']==len(measured) and len(measured)<=lim['max_final_measured_edge'],'measured frame sequence/deadline')
            measured.append(f)
    tr,su=prelude(side,setup,lim);need(measured,'no measured rows')
    # Reject missing, duplicate, gratuitous, post-end or unsupported fixture actions.
    need([x.get('kind') for x in marks]==['store','store','phase','drain','end'],'marker identities/order')
    need(all(integer(x.get('edge'),0,len(measured)-1) for x in marks) and all(a['edge']<b['edge'] for a,b in zip(marks,marks[1:])),'physical marker range/order')
    phase,drain,end=[x['edge'] for x in marks[-3:]]
    need(end==len(measured)-1 and lim['min_post_drain_quiet']<=end-drain<=lim['max_post_drain_quiet'],'incomplete tail or post-end sample')
    frames1=[]; stamp=None
    for i,f in enumerate(measured):
        v=inspect(f);need(v.settled and not (v.alarm or v.reset),'invalid measured public pins')
        if i==phase or i>=drain: need(v.idle,'public link/core/memory/pending activity on boundary or quiet tail')
        if i==drain: stamp=v.stamp
        if i>=drain: need(v.stamp==stamp,'link cursor or counter changed in quiet tail')
        frames1.append({'schema':1,'edge':i,'pending':f['pending'],'dies':[{k:d[k] for k in V1} for d in f['dies']]})
    events=rows(frames1,marks)
    budget=Budget(*(lim[k] for k in ['start_to_store_a','store_a_to_store_b','store_b_to_phase','phase_to_final_grant','final_grant_to_drain','min_post_drain_quiet','max_post_drain_quiet']))
    need(budget.total==lim['max_final_measured_edge'],'policy cap mismatch')
    final=policy(events,budget)  # fixed ordinary only; phase spans plus full-data/permissions golden oracle
    need(tuple(final)==('S','O') and prearm_check(frames1,events),'independent ownership/held-grant contract')
    grants=[e for e in events if e['kind']=='grant']; stalls=[e for e in events if e['kind']=='stall']
    need(len(grants)==3 and len(stalls)==2 and tuple(grants[-1]['data'])==P2 and len(P2)==8,'final full-sector contract')
    anchors=[0,marks[0]['edge'],marks[1]['edge'],phase,grants[-1]['edge'],drain,end]
    return {'training_edges':tr,'setup_edges':su,'measured_edges':len(measured),'final_measured_edge':end,'phase_spans':[b-a for a,b in zip(anchors,anchors[1:])],'stall_edges':[e['edge'] for e in stalls],'last_data_words_u64':list(grants[-1]['data']),'endpoint_permissions':{'0:1':'S','1:2':'O'}}


def fixed_driver_observations(frames,markers):
    # Native scheduler: accepted first grant/store, a complete PrearmB edge, then OfferB.
    ms=[f for f in frames if f['phase']=='measured']; need(len(ms)>0 and [f['edge'] for f in ms]==list(range(len(ms))),'measured sequence')
    store_a,store_b,phase,drain,end=markers
    need([m['kind'] for m in markers]==['store','store','phase','drain','end'] and (store_a['ep'],store_b['ep'])==('0:1','1:2'),'expected fixture actions')
    def valid_b(f):
        off=2*659+658; return (f['dies'][1]['req'][off//32]>>(off%32))&1
    first=next((i for i,f in enumerate(ms) if valid_b(f)),None)
    need(first is not None and first>=1 and first==store_a['edge']+2,'native store/prearm/first B offer edge spacing')
    pre=first-1
    need(not valid_b(ms[pre]),'B request valid during preceding prearm edge')
    # Native fixture drives only B ready low in this single contiguous period.
    for i,f in enumerate(ms):
        want=0xb if pre<=i<store_b['edge'] else 0xf
        need([d['ready'][3] for d in f['dies']]==[0xf,want],'physical response-ready differs from fixed native drive at '+str(i))
    need(end['edge']==len(ms)-1 and end['edge']-drain['edge']==4,'fixed native four-edge tail')
    return {'preoffer_ready_low_edge':pre,'first_b_offer':first,'b_accepting_grant':store_b['edge'],'fixed_tail':4}



# Explicit, closed readback boundary. A matching capture digest ties the files
# to caller-declared bytes; it does not certify who produced those bytes.
TRACE_NAMES = ("raw-v2.jsonl", "markers.jsonl", "prelude-v1.jsonl")
POLICY_LIMITS = {
    "training_edges": 220, "setup_edges": 220, "start_to_store_a": 600,
    "store_a_to_store_b": 600, "store_b_to_phase": 220,
    "phase_to_final_grant": 600, "final_grant_to_drain": 220,
    "min_post_drain_quiet": 4, "max_post_drain_quiet": 8,
    "max_final_measured_edge": 2248,
}
HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)
LINE_MAX = 200_000
TRACE_LIMITS = {
    "raw-v2.jsonl": (128 * 2**20, 220 + 2248 + 1),
    "markers.jsonl": (8192, 5),
    "prelude-v1.jsonl": (2**20, 220 + 220),
}


def _obj_pairs(pairs):
    d = dict(pairs)
    need(len(d) == len(pairs), "duplicate JSON field")
    return d


def _forbidden_number(value):
    raise ValueError("non-finite JSON number")


def _finite_float(value):
    result = float(value)
    need(math.isfinite(result), "non-finite JSON number")
    return result


def _decode(data):
    value = json.loads(data, object_pairs_hook=_obj_pairs,
                       parse_constant=_forbidden_number, parse_float=_finite_float)
    need(type(value) is dict, "JSON record is not an object")
    return value


def _explicit_path(path):
    p = Path(os.path.abspath(path))
    need(p.resolve(strict=True) == p and not p.is_symlink(), "aliased input " + p.name)
    return p


def _file_stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink


@contextmanager
def _plain_reader(path, maximum, size=None):
    p = _explicit_path(path)
    first = p.lstat()
    need(stat.S_ISREG(first.st_mode) and first.st_nlink == 1, "not one regular file: " + p.name)
    need(0 < first.st_size <= maximum and (size is None or first.st_size == size),
         "size or cap mismatch: " + p.name)
    # Check the opened descriptor and the pathname, and parse the same bytes
    # we hash. Do not rely on a separate check-then-reopen identity pass.
    with p.open("rb") as stream:
        need(_file_stamp(os.fstat(stream.fileno())) == _file_stamp(first), "changed before read: " + p.name)
        yield stream
        need(_file_stamp(os.fstat(stream.fileno())) == _file_stamp(first) and
             _file_stamp(p.lstat()) == _file_stamp(first), "changed during read: " + p.name)


def _hex(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def _read_document(path, digest, bytecap):
    need(_hex(digest), "a declared lowercase SHA-256 is required")
    with _plain_reader(path, bytecap) as f:
        data = f.read(bytecap + 1)
        need(len(data) <= bytecap and hashlib.sha256(data).hexdigest() == digest,
             "declared digest mismatch: " + Path(path).name)
    return _decode(data)


def _limits(policy_doc):
    need(type(policy_doc.get("schema")) is int and policy_doc["schema"] == 1,
         "expected explicit ordinary v2 policy schema")
    lim = policy_doc.get("limits")
    need(type(lim) is dict and lim == POLICY_LIMITS and all(type(v) is int for v in lim.values()),
         "ordinary v2 policy bounds changed")
    prior = policy_doc.get("prior_not_reclassified")
    need(type(prior) is dict and type(prior.get("original_bound")) is int and
         prior["original_bound"] == 160 and type(prior.get("measurements")) is int and
         prior["measurements"] == 258 and prior.get("original_result") == "rejected_deadline",
         "original 160-edge rejection must remain historical")
    return lim


def _trace_identities(capture_doc):
    files = capture_doc.get("trace_artifacts")
    need(type(files) is dict and set(files) == set(TRACE_NAMES), "capture must identify exactly three trace files")
    for name, item in files.items():
        need(type(item) is dict and set(item) == {"bytes", "sha256"} and
             type(item["bytes"]) is int and 0 < item["bytes"] <= TRACE_LIMITS[name][0] and _hex(item["sha256"]),
             "invalid capture identity: " + name)
    return files


def _trace_rows(path, identity, bytecap, rowcap):
    h = hashlib.sha256()
    total = 0
    result = []
    with _plain_reader(path, bytecap, identity["bytes"]) as f:
        while True:
            line = f.readline(LINE_MAX + 1)
            if not line:
                break
            total += len(line)
            need(len(line) <= LINE_MAX and line.endswith(b"\n") and
                 len(result) < rowcap and total <= bytecap, "invalid trace line or cap: " + path.name)
            h.update(line)
            result.append(_decode(line))
        need(total == identity["bytes"] and h.hexdigest() == identity["sha256"],
             "trace digest mismatch: " + path.name)
    need(bool(result), "missing trace records: " + path.name)
    return result


def _check_bound_trace(trace_dir, policy_doc, capture_doc):
    lim = _limits(policy_doc)
    files = _trace_identities(capture_doc)
    directory = _explicit_path(trace_dir)
    need(directory.is_dir() and {p.name for p in directory.iterdir()} == set(TRACE_NAMES),
         "trace directory must contain only the three explicit files")
    frames, markers, prelude_rows = (
        _trace_rows(directory / name, files[name], *TRACE_LIMITS[name]) for name in TRACE_NAMES
    )
    v2 = score(frames, markers, prelude_rows, lim)
    exact = fixed_driver_observations(frames, markers)
    permissions = v2.pop("endpoint_permissions")
    return {
        "schema": 1,
        "status": "ACCEPTED_TRACE_ONLY",
        "trace_artifacts": files,
        "measured_from_trace": v2,
        "fixed_driver_observations": exact,
        "inferred_contract": {"endpoint_permissions": permissions},
        "original_160_edge_contract": {"bound": 160, "historical_result": "rejected_deadline", "reclassified": False},
        "scope": ("Caller-pinned ordinary trace only. No simulator, build, runner, "
                  "source, freshness, hardware, assertion activation, or broader suite attestation."),
    }


def validate(trace_dir, policy_path, policy_sha256, capture_path, capture_sha256):
    """Read, hash and validate explicit artifacts; no side effects or discovery."""
    policy_doc = _read_document(policy_path, policy_sha256, 32 * 1024)
    capture_doc = _read_document(capture_path, capture_sha256, 2**20)
    result = _check_bound_trace(trace_dir, policy_doc, capture_doc)
    result.update(policy_sha256=policy_sha256, capture_sha256=capture_sha256)
    return result


def cli(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--trace-dir", type=Path, required=True)
    ap.add_argument("--policy", type=Path, required=True)
    ap.add_argument("--policy-sha256", required=True)
    ap.add_argument("--capture", type=Path, required=True)
    ap.add_argument("--capture-sha256", required=True)
    args = ap.parse_args(argv)
    try:
        result = validate(args.trace_dir, args.policy, args.policy_sha256, args.capture, args.capture_sha256)
    except (OSError, ValueError, TypeError, KeyError, IndexError, StopIteration, RecursionError) as exc:
        print("TRACE_REJECTED: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(cli())
