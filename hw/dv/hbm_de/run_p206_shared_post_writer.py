#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the actual shared writer composition with a genuinely held scoped B."""
import argparse
from hashlib import file_digest,sha256
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import shutil
import sys

DV=Path("hw/dv/hbm_de")
R=Path("hw/rtl")
PRIOR=DV/"run_p158_tmem_i8_kpair.py"
STOCK=DV/"run_dxa_v2_guarded_descriptor_service.py"
SCOPE=Path("hw/dv/noc_coherence/sim/run_p141_clean_paired_sram_empty_way.py")
TOOLS=DV/"test_dxa_v2_cta_lmem_bridge.py"
BOARD=DV/"tb_dxa_v2_guarded_descriptor_service_top.sv"
DRIVER=DV/"tb_dxa_v2_guarded_descriptor_service.cpp"
PREV_BOARD=DV/"derive_p163_descriptor_queue_board.py"
PREV_DRIVER=DV/"derive_p163_descriptor_queue_driver.py"
MID_BOARD=DV/"derive_p164_descriptor_host_ingress_board.py"
MID_DRIVER=DV/"derive_p164_descriptor_host_ingress_driver.py"
PROJ_BOARD=DV/"derive_p165_banked_descriptor_queue_board.py"
PROJ_DRIVER=DV/"derive_p165_banked_descriptor_queue_driver.py"
PKG=R/"dxa/v2/VX_dxa_v2_b2_descriptor_queue_pkg.sv"
TOP="tb_p165_banked_descriptor_queue_top"
MODEL="V"+TOP

def need(ok,detail):
    if not ok: raise ValueError(detail)

def digest(p):
    need(p.resolve(strict=True)==p and p.is_file(),f"unbound regular role {p}")
    with p.open("rb") as f: return file_digest(f,"sha256").hexdigest()

def checked(paths):
    for p,h in paths.items(): need(digest(p)==h,f"changed role {p}")

def doc(p,data):
    with p.open("x") as f: json.dump(data,f,sort_keys=True,indent=2)

def roles_for(command, obj, found, count):
    rows=(obj/(MODEL+"__verFiles.dat")).read_text().splitlines()
    argv=[shlex.split(x) for x in rows if x.startswith("C ")]
    need(len(argv)==1 and len(argv[0])==2 and shlex.split(argv[0][1])==list(map(str,command[1:])),
         "unexpected actual Verilator command")
    opened={}
    for line in rows:
        if not line.startswith("S "): continue
        fields=shlex.split(line)
        need(len(fields)==9 and fields[1].isdigit(),"invalid actual frontend role")
        p=Path(fields[-1])
        need(p in found and p not in opened and p.stat().st_size==int(fields[1]),"unlisted role or wrong extent")
        opened[p]=digest(p)
    need(opened==found and len(opened)==count,"source closure changed")
    return {str(p):h for p,h in opened.items()}

def run(a):
    source,build,out,vr,ver=(Path(getattr(a,k)).resolve(strict=True) for k in
        ("source_root","build_root","out_dir","verilator_root","verilator"))
    need(not build.is_relative_to(source) and out.is_relative_to(build) and out!=build and not any(out.iterdir()),
         "requires new configured out-of-tree evidence directory")
    config=(build/"config.mk").read_text()
    need(re.search(r"^PROFILE\s*[:+?]?=\s*aigpu-b2-tile\s*$",config,re.M)
         and re.search(r"^XLEN\s*[:+?]?=\s*64\s*$",config,re.M),"not exact B2 RV64 profile")
    mounted_claim=a.initial_scoped_claim or a.handoff_post_transport
    if a.handoff_post_transport:
        profile="P209"
        manifest=DV/"p209_handoff_post_transport_manifest.json"
        expected_manifest="6ee9882479f1656cbbfaa8f23002d004039a4fd8661911040961ff25e7040c98"
    elif a.initial_scoped_claim:
        profile = "P208"
        manifest=DV/"p208_scoped_writer_route_claim_manifest.json"
        expected_manifest="bacb1fe87046cc38a695871b89bdbfcee227418308675430663bbe0d9f78001f"
    elif a.mapped_ingress_chain:
        profile = "P207"
        manifest=DV/"p207_mapped_ingress_chain_manifest.json"
        expected_manifest="80c606b24d271e93b0212a6e08f6810f4aa24d3285e3bfb9e630cabf14ac4ef3"
    else:
        profile = "P206"
        manifest=DV/"p206_shared_post_writer_manifest.json"
        expected_manifest="eaf98ef00e1922d850d62b85ebc63e81e8f1cdee8241127fafdd0215d6653bca"
    open_count, order_count = (99,67) if a.handoff_post_transport else (98,66) if mounted_claim else (97,65)
    need(digest(source/manifest)==expected_manifest,f"exact {profile} source manifest changed")
    data=json.loads((source/manifest).read_text())
    evidence=data["evidence"]
    roles={Path(n):h for n,h in data["pinned_source"].items()}
    roles[manifest]=digest(source/manifest)
    script=Path(__file__).resolve().relative_to(source); roles[script]=digest(source/script)
    repo_files={source/n:h for n,h in roles.items()}
    checked(repo_files)
    legacy=runpy.run_path(str(source/STOCK))
    prior=runpy.run_path(str(source/PRIOR))
    shared=runpy.run_path(str(source/SCOPE))
    warning=legacy["stock_checker"](source/TOOLS,roles[TOOLS])
    kit=vr.parents[1]
    need(vr==kit/"share/verilator" and ver==kit/"bin/verilator","not the exact pinned tool root")
    tool_files={kit/n:h for n,h in shared["TOOL_FILES"].items()}
    support={vr/"include"/n:digest(vr/"include"/n) for n in prior["SUPPORT"]}
    support[vr/"include/verilated.mk"]=prior["MAKE_RULES_SHA"]
    need(sha256("".join(f"{h}  {p.name}\n" for p,h in support.items() if p.name!="verilated.mk").encode()).hexdigest()==prior["SUPPORT_SHA"],
         "compact runtime headers changed")
    native_files={Path(n):h for n,h in (shared["NATIVE_EXECUTABLES"]|prior["AUX_TOOLS"]).items()}
    checked(tool_files|support)
    checked({p.resolve(strict=True):h for p,h in native_files.items()})
    temp=out/"tmp"; temp.mkdir()
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(LC_ALL="C",CCACHE_DISABLE="1",PYTHONDONTWRITEBYTECODE="1",VERILATOR_ROOT=str(vr),TMPDIR=str(temp))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    scope=shared["ScopedRun"](out,env)
    head=prior["checkout"](scope,source,roles,"before")
    need(re.match(rb"Verilator 5\.050(?:\s|$)",scope.exec("version",(ver,"--version"),out)),"wrong translator version")
    generated=out/"generated"; generated.mkdir()
    board=generated/(TOP+".sv")
    legacy_driver=generated/"p165-driver.cpp"
    prior_driver=generated/"p186-driver.cpp"
    prior_post_driver=generated/"p187-driver.cpp"
    prior_host_driver=generated/"p188-driver.cpp"
    prior_ledger_driver=generated/"p189-driver.cpp"
    prior_repeat_driver=generated/"p190-driver.cpp"
    prior_third_driver=generated/"p191-driver.cpp"
    prior_typed_driver=generated/"p192-driver.cpp"
    prior_allocator_driver=generated/"p193-driver.cpp"
    prior_fourth_driver=generated/"p194-driver.cpp"
    prior_scoped_post_driver=generated/"p195-driver.cpp"
    prior_client_driver=generated/"p196-driver.cpp"
    prior_fifth_driver=generated/"p197-driver.cpp"
    p200_driver=generated/"p200-driver.cpp"
    p201_driver=generated/"p201-driver.cpp"
    p202_driver=generated/"p202-driver.cpp"
    p203_driver=generated/"p203-driver.cpp"
    p204_driver=generated/"p204-driver.cpp"
    p205_driver=generated/"p205-driver.cpp"
    driver=generated/(TOP+".cpp")
    prev_board=generated/"p163-board.sv"; prev_driver=generated/"p163-driver.cpp"
    scope.exec("derive-parent-board",(sys.executable,"-B",source/PREV_BOARD,"--source",source/BOARD,
                            "--package",source/PKG,"--out",prev_board),generated)
    scope.exec("derive-parent-driver",(sys.executable,"-B",source/PREV_DRIVER,"--source",source/DRIVER,
                            "--out",prev_driver),generated)
    mid_board=generated/"p164-board.sv"; mid_driver=generated/"p164-driver.cpp"
    scope.exec("derive-intake-board",(sys.executable,"-B",source/MID_BOARD,"--source",prev_board,"--out",mid_board),generated)
    scope.exec("derive-intake-driver",(sys.executable,"-B",source/MID_DRIVER,"--source",prev_driver,"--out",mid_driver),generated)
    scope.exec("derive-board",(sys.executable,"-B",source/PROJ_BOARD,"--source",mid_board,"--out",board),generated)
    scope.exec("derive-driver",(sys.executable,"-B",source/PROJ_DRIVER,"--source",mid_driver,"--out",legacy_driver),generated)
    need((digest(board),digest(legacy_driver))==(evidence["legacy_board"],evidence["legacy_driver"]),
         "exact unmodified P165 inputs changed")
    projected=out/"projected"
    reference=out/"p186-input-reference"; reference.mkdir()
    prior_bank_rev="c8c8463a140799b6eb0d03c84288be6714e88129"
    bank_role=R/"dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv"
    seed_role=R/"dxa/v2/VX_dxa_v2_b2_descriptor_media_seed_owner.sv"
    history=("/usr/bin/git","--no-optional-locks","-C",source)
    scope.exec("p186-bank-ancestry",(*history,"merge-base","--is-ancestor",prior_bank_rev,head),reference)
    raw_bank=scope.exec("p186-bank-raw",(*history,"show",prior_bank_rev+":"+str(bank_role)),reference)
    need(sha256(raw_bank).hexdigest()=="0215bf468915c3da19cfa66e9e877f78c6c4226cce5946260c3a09fa1fd00e3e",
         "changed exact historical P186 bank input")
    for role,raw in ((bank_role,raw_bank),(seed_role,(source/seed_role).read_bytes())):
        target=reference/role; target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(raw)
    scope.exec("project-warm-board",(sys.executable,"-I","-S","-B",source/DV/"project_p186_metadata_warm.py",
              "--source-root",reference,"--p165-board",board,"--out",projected),generated)
    scope.exec("project-warm-driver",(sys.executable,"-I","-S","-B",source/DV/"project_p186_metadata_driver.py",
              "--source",legacy_driver,"--out",prior_driver),generated)
    need(digest(prior_driver)==evidence["prior_driver"],"changed exact P186 driver")
    posted=out/"posted"; posted.mkdir()
    chooser=source/DV/"project_p200_scoped_writer_board.py"
    warm_projector=source/DV/"project_p187_warm_post.py"
    scope.exec("project-post-board-only",(sys.executable,"-I","-S","-B",chooser,"--role","warm-board",
              "--warm-projector",warm_projector,"--source",projected/(TOP+".sv"),"--out",posted/(TOP+".sv")),generated)
    scope.exec("project-post-driver",(sys.executable,"-I","-S","-B",source/DV/"project_p187_warm_post_driver.py",
              "--source",prior_driver,"--out",prior_post_driver),generated)
    need(digest(prior_post_driver)==evidence["prior_post_driver"],"changed exact P187 driver")
    scope.exec("project-warm-host",(sys.executable,"-I","-S","-B",source/DV/"project_p188_warm_host_driver.py",
              "--source",prior_post_driver,"--out",prior_host_driver),generated)
    need(digest(prior_host_driver)==evidence["prior_host_driver"],"changed exact P188 mounted host driver")
    ledger=out/"ledger"; ledger.mkdir()
    scope.exec("project-ledger-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p189_generation_ledger_board.py","--source",posted/(TOP+".sv"),
       "--out",ledger/(TOP+".sv")),generated)
    scope.exec("project-ledger-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p189_generation_ledger_driver.py","--source",prior_host_driver,
       "--out",prior_ledger_driver),generated)
    need(digest(prior_ledger_driver)==evidence["prior_ledger_driver"],"changed exact P189 ledger driver")
    repeated=out/"repeat"; repeated.mkdir()
    scope.exec("project-repeat-lifecycle",(sys.executable,"-I","-S","-B",
       source/DV/"project_p190_lifecycle.py","--controller",
       source/R/"dxa/v2/VX_dxa_v2_b2_metadata_rollover_ctl.sv","--seed",
       projected/R/"dxa/v2/VX_dxa_v2_b2_descriptor_media_seed_owner.sv","--out",repeated),generated)
    scope.exec("project-repeat-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p190_repeat_board.py","--bank",projected/R/"dxa/v2/VX_dxa_v2_b2_banked_descriptor_queue.sv",
       "--board",ledger/(TOP+".sv"),"--out",repeated),generated)
    scope.exec("project-repeat-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p190_repeat_driver.py","--source",prior_ledger_driver,"--out",prior_repeat_driver),generated)
    need(digest(prior_repeat_driver)==evidence["prior_repeat_driver"],"changed exact P190 repeat driver")
    third=out/"third"; third.mkdir()
    writer="VX_dxa_v2_b2_transport_axil_writer.sv"
    scope.exec("project-third-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p191_third_post_board.py","--source",repeated/(TOP+".sv"),
       "--out",third/(TOP+".sv")),generated)
    scope.exec("project-third-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p191_third_post_driver.py","--source",prior_repeat_driver,"--out",prior_third_driver),generated)
    need(digest(prior_third_driver)==evidence["prior_third_driver"],"changed exact P191 third POST driver")
    scope.exec("project-typed-third-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p192_typed_third_driver.py","--source",prior_third_driver,
       "--out",prior_typed_driver),generated)
    need(digest(prior_typed_driver)==evidence["prior_typed_driver"],"changed exact inherited P192 driver")
    allocator=out/"allocator"; allocator.mkdir()
    scope.exec("project-allocator-board",(sys.executable,"-I","-S","-B",
       source/DV/"project_p193_allocator_board.py","--source",third/(TOP+".sv"),
       "--out",allocator/(TOP+".sv")),generated)
    scope.exec("project-allocator-driver",(sys.executable,"-I","-S","-B",
       source/DV/"project_p193_allocator_driver.py","--source",prior_typed_driver,
       "--out",prior_allocator_driver),generated)
    need(digest(prior_allocator_driver)==evidence["prior_allocator_driver"],"changed exact P193 prospective allocator driver")
    lifecycle=out/"lifecycle";lifecycle.mkdir()
    window=out/"window";window.mkdir()
    scope.exec("project-reusable-lifecycle",(sys.executable,"-I","-S","-B",
        source/DV/"project_p194_reusable_lifecycle.py","--controller",repeated/"VX_dxa_v2_b2_metadata_rollover_ctl.sv",
        "--seed",repeated/"VX_dxa_v2_b2_descriptor_media_seed_owner.sv","--out",lifecycle),generated)
    scope.exec("project-fourth-window",(sys.executable,"-I","-S","-B",
        source/DV/"project_p194_generation_board.py","--bank",repeated/"VX_dxa_v2_b2_banked_descriptor_queue.sv",
        "--board",allocator/(TOP+".sv"),"--out",window),generated)
    scope.exec("project-fourth-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p194_generation_driver.py","--source",prior_allocator_driver,"--out",prior_fourth_driver),generated)
    need(digest(prior_fourth_driver)==evidence["prior_fourth_driver"],"changed exact P194 reused lifecycle driver")
    scopedpost=out/"scopedpost";scopedpost.mkdir()
    scope.exec("project-scoped-post-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p195_scoped_post_board.py","--source",window/(TOP+".sv"),
        "--out",scopedpost/(TOP+".sv")),generated)
    scope.exec("project-scoped-post-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p195_scoped_post_driver.py","--source",prior_fourth_driver,
        "--out",prior_scoped_post_driver),generated)
    need(digest(prior_scoped_post_driver)==evidence["prior_scoped_post_driver"],"changed exact P195 scoped POST driver")
    client=out/"client";client.mkdir()
    scope.exec("project-scoped-client-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p196_scoped_client_board.py","--source",scopedpost/(TOP+".sv"),
        "--out",client/(TOP+".sv")),generated)
    scope.exec("project-scoped-client-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p196_scoped_client_driver.py","--source",prior_scoped_post_driver,
        "--out",prior_client_driver),generated)
    need(digest(prior_client_driver)==evidence["prior_client_driver"],"changed exact P196 scoped client driver")
    fifth=out/"fifth";fifth.mkdir()
    scope.exec("project-fifth-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p197_fifth_generation_board.py","--source",client/(TOP+".sv"),
        "--out",fifth/(TOP+".sv")),generated)
    scope.exec("project-fifth-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p197_fifth_generation_driver.py","--source",prior_client_driver,
        "--out",prior_fifth_driver),generated)
    need(digest(prior_fifth_driver)==evidence["prior_fifth_driver"],"changed exact P197 fifth generation driver")
    rearmed=out/"rearmed";rearmed.mkdir()
    scope.exec("project-rearmed-board",(sys.executable,"-I","-S","-B",
        source/DV/"project_p198_rearmed_post_board.py","--source",fifth/(TOP+".sv"),
        "--out",rearmed/(TOP+".sv")),generated)
    scope.exec("project-rearmed-driver",(sys.executable,"-I","-S","-B",
        source/DV/"project_p198_rearmed_post_driver.py","--source",prior_fifth_driver,
        "--out",p200_driver),generated)
    need(digest(p200_driver)==evidence["p200_driver"],"changed exact P200 mounted driver")
    selected=out/"selected"; selected.mkdir()
    scope.exec("choose-tracked-writer",(sys.executable,"-I","-S","-B",chooser,"--source",rearmed/(TOP+".sv"),
        "--out",selected/(TOP+".sv")),generated)
    debt_board=out/"debt-board"; debt_board.mkdir()
    debt_project=source/DV/"project_p201_post_writer_debt.py"
    for role,before,after in (("board",selected/(TOP+".sv"),debt_board/(TOP+".sv")),("driver",p200_driver,p201_driver)):
        scope.exec("project-debt-"+role,(sys.executable,"-I","-S","-B",debt_project,"--role",role,
            "--source",before,"--out",after),generated)
    need(digest(p201_driver)==evidence["p201_driver"],"changed exact P201 mounted driver")
    witness_board=out/"witness-board"; witness_board.mkdir()
    witness_project=source/DV/"project_p202_checked_witness.py"
    for role,before,after in (("board",debt_board/(TOP+".sv"),witness_board/(TOP+".sv")),("driver",p201_driver,p202_driver)):
        scope.exec("project-witness-"+role,(sys.executable,"-I","-S","-B",witness_project,"--role",role,
            "--source",before,"--out",after),generated)
    need(digest(p202_driver)==evidence["p202_driver"],"changed exact P202 mounted driver")
    stage_board=out/"stage-board"; stage_board.mkdir()
    stage_project=source/DV/"project_p203_stage_observation.py"
    bank_name=bank_role.name
    for role,before,after in (("bank",window/bank_name,stage_board/bank_name),
            ("board",witness_board/(TOP+".sv"),stage_board/(TOP+".sv")),("driver",p202_driver,p203_driver)):
        scope.exec("project-stage-"+role,(sys.executable,"-I","-S","-B",stage_project,"--role",role,
            "--source",before,"--out",after),generated)
    need(digest(p203_driver)==evidence["p203_driver"],"changed exact P203 mounted driver")
    retire_board=out/"retire-board"; retire_board.mkdir()
    retire_project=source/DV/"project_p204_retire_observation.py"
    for role,before,after in (("bank",stage_board/bank_name,retire_board/bank_name),
            ("board",stage_board/(TOP+".sv"),retire_board/(TOP+".sv")),("driver",p203_driver,p204_driver)):
        scope.exec("project-retire-"+role,(sys.executable,"-I","-S","-B",retire_project,"--role",role,
            "--source",before,"--out",after),generated)
    need(digest(p204_driver)==evidence["p204_driver"],"changed exact P204 mounted driver")
    dispatch_board=out/"dispatch-board"; dispatch_board.mkdir()
    dispatch_project=source/DV/"project_p205_dispatch_observation.py"
    cold_guard=source/R/"dxa/v2/VX_dxa_v2_b2_guarded_descriptor_queue.sv"
    for role,before,after in (("guard",cold_guard,dispatch_board/cold_guard.name),
            ("bank",retire_board/bank_name,dispatch_board/bank_name),
            ("board",retire_board/(TOP+".sv"),dispatch_board/(TOP+".sv")),("driver",p204_driver,p205_driver)):
        scope.exec("project-dispatch-"+role,(sys.executable,"-I","-S","-B",dispatch_project,"--role",role,
            "--source",before,"--out",after),generated)
    need(digest(p205_driver)==evidence["p205_driver"],"changed exact P205 mounted driver")
    shared_board=out/"shared-board"; shared_board.mkdir()
    shared_driver=generated/"p206-driver.cpp" if mounted_claim else driver
    writer_project=source/DV/"project_p206_shared_post_writer.py"
    for role,before,after in (("board",dispatch_board/(TOP+".sv"),shared_board/(TOP+".sv")),
            ("driver",p205_driver,shared_driver)):
        scope.exec("project-shared-"+role,(sys.executable,"-I","-S","-B",writer_project,"--role",role,
            "--source",before,"--out",after),generated)
    need(digest(shared_driver)==evidence.get("p206_driver",evidence["driver"]),
         "changed actual mounted shared writer precursor")
    claim_board=out/"claim-board"
    if mounted_claim:
        claim_board.mkdir()
        route_project=source/DV/"project_p208_scoped_writer_route_claim.py"
        for role,before,after in (("board",shared_board/(TOP+".sv"),claim_board/(TOP+".sv")),
                                  ("driver",shared_driver,driver)):
            scope.exec("project-claim-"+role,(sys.executable,"-I","-S","-B",route_project,
                "--role",role,"--source",before,"--out",after),generated)
        need(digest(driver)==evidence["driver"],"changed actual route-claim host probe")
    transport_board=out/"transport-board"
    if a.handoff_post_transport:
        transport_board.mkdir()
        transport_project=source/DV/"project_p209_handoff_post_transport.py"
        scope.exec("project-transport",(sys.executable,"-I","-S","-B",transport_project,
            "--source",claim_board/(TOP+".sv"),"--out",transport_board/(TOP+".sv")),generated)
    stem={"transport-board":transport_board,"claim-board":claim_board,"shared-board":shared_board,"dispatch-board":dispatch_board,"retire-board":retire_board,"stage-board":stage_board,"witness-board":witness_board,"debt-board":debt_board,"selected":selected,"repository":source,"configured":build,"kit":kit,"projected":projected,"posted":posted,"ledger":ledger,"repeat":repeated,"third":third,"allocator":allocator,"lifecycle":lifecycle,"window":window,"scopedpost":scopedpost,"client":client,"fifth":fifth,"rearmed":rearmed}
    loads={stem[k]/n:h for k,n,h in data["opened"]}
    checked(loads)
    rtl=source/R
    folder=out/"mounted"; folder.mkdir(); obj=folder/"obj"
    frontier=[stem[k]/n for k,n in data["ordered"]]
    need(len(frontier)==len(set(frontier))==order_count,"unbound ordered HDL")
    owner_names=("VX_dxa_v2_b2_scoped_post_owner","VX_dxa_v2_b2_warm_post_owner")
    product_owners=tuple(source/R/"dxa/v2"/(n+".sv") for n in owner_names)
    for path in product_owners:
        need([p for p in frontier if p.name==path.name]==[path]
             and [p for p in loads if p.name==path.name]==[path],"POST owner is not a single tracked role")
    scoped_writer=source/R/"dxa/v2/VX_dxa_v2_b2_scoped_transport_axil_writer.sv"
    legacy_writer=source/R/"dxa/v2"/writer
    need([p for p in frontier if p.name==scoped_writer.name]==[scoped_writer]
         and [p for p in loads if p.name==scoped_writer.name]==[scoped_writer]
         and all(p.name!=writer for p in (*frontier,*loads)),"mounted writer did not bind one tracked implementation")
    debt_leaf=source/R/"dxa/v2/VX_dxa_v2_b2_post_writer_debt_lane.sv"
    need([p for p in frontier if p.name==debt_leaf.name]==[debt_leaf]
         and [p for p in loads if p.name==debt_leaf.name]==[debt_leaf],"missing actual tracked debt lane")
    checked_ledger=source/R/"dxa/v2/VX_dxa_v2_b2_generation_drain_ledger.sv"
    need([p for p in frontier if p.name==checked_ledger.name]==[checked_ledger]
         and [p for p in loads if p.name==checked_ledger.name]==[checked_ledger],"missing actual tracked witness ledger")
    raw_stage_host=source/R/"dxa/v2/VX_dxa_v2_b2_host_descriptor_queue.sv"
    for active in (raw_stage_host,dispatch_board/cold_guard.name,dispatch_board/bank_name):
        need([p for p in frontier if p.name==active.name]==[active]
             and [p for p in loads if p.name==active.name]==[active],"wrong actual dispatch observation roles")
    shared_writer=source/R/"dxa/v2/VX_dxa_v2_b2_shared_post_writer.sv"
    need([p for p in frontier if p.name==shared_writer.name]==[shared_writer]
         and [p for p in loads if p.name==shared_writer.name]==[shared_writer],"missing actual tracked shared writer composition")
    route_claim=source/R/"dxa/v2/VX_dxa_v2_b2_scoped_writer_route_claim.sv"
    if mounted_claim:
        need([p for p in frontier if p.name==route_claim.name]==[route_claim]
             and [p for p in loads if p.name==route_claim.name]==[route_claim],
             "missing actual tracked initial route claimant")
    transport=source/R/"dxa/v2/VX_dxa_v2_b2_handoff_post_transport.sv"
    if a.handoff_post_transport:
        need([p for p in frontier if p.name==transport.name]==[transport]
             and [p for p in loads if p.name==transport.name]==[transport],
             "missing actual tracked connected transport")
    cmd=[ver,"--cc","--output-split","20000","--Mdir",obj,"--assert","-Wall","-Wno-fatal",
        "--language","1800-2012","-DASSERTIONS","-DSIMULATION","-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
        *(f"-I{n}" for n in (build/"hw",rtl,rtl/"mem",rtl/"libs",rtl/"cp")),
        source/"hw/unittest/verilator.vlt.in","--top-module",TOP,*frontier]
    main_command=tuple(cmd)
    transcript=scope.exec("translate",cmd,folder,maximum=180)
    # Stock P34 authorized exactly these five full diagnostic blocks; a new
    # warning in any new role or any alteration in a legacy block still fails.
    warning.check_stock_diagnostics(transcript.decode())
    doc(folder/"actual-opens.json",roles_for(cmd,obj,loads,open_count))
    need(digest(obj/(MODEL+".h"))==evidence["header"],"actual generated ABI changed")
    host_include=source/"sw/runtime/include/experimental"
    host_dir=source/"sw/runtime/common"
    host_objects=[]
    for name in ("dxa_le128","dxa_guarded_batch","dxa_transport_client","dxa_warm_client",
                 "dxa_third_post_client","dxa_scoped_post_client"):
        o=folder/(name+".o")
        scope.exec("compile-"+name,("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Wconversion",
                   "-Wsign-conversion","-Werror","-pedantic-errors","-I"+str(host_include),
                   "-c",host_dir/(name+".cpp"),"-o",o),folder,maximum=90)
        need(o.read_bytes().startswith(b"\x7fELF"),"not a genuine host object")
        host_objects.append(o)
    host_units={}
    for label,flags in (("strict",()),("ubsan",("-fsanitize=undefined","-fno-sanitize-recover=undefined"))):
        exe=folder/("host-"+label)
        host_names=("dxa_le128","dxa_guarded_batch","dxa_transport_client","dxa_warm_client")
        sources=tuple(host_dir/(n+".cpp") for n in host_names)
        scope.exec("compile-unit-"+label,("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
                   "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors",*flags,
                   "-I"+str(host_include),source/DV/"test_dxa_warm_client.cpp",*sources,"-o",exe),folder,maximum=180)
        raw=scope.exec("unit-"+label,(exe,),folder)
        need(sha256(raw).hexdigest()==evidence["host_unit"],"host typed fixture changed")
        host_units[label]={"elf_sha256":digest(exe),"stdout_sha256":sha256(raw).hexdigest(),
                           "terminal":raw.decode().strip()}
    third_host_units={}
    for label,flags in (("strict",()),("ubsan",("-fsanitize=undefined","-fno-sanitize-recover=undefined"))):
        exe=folder/("third-host-"+label)
        names=("dxa_le128","dxa_guarded_batch","dxa_transport_client","dxa_warm_client","dxa_third_post_client")
        sources=tuple(host_dir/(n+".cpp") for n in names)
        scope.exec("compile-third-unit-"+label,("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
                   "-Wconversion","-Wsign-conversion","-Werror","-pedantic-errors",*flags,
                   "-I"+str(host_include),source/DV/"test_dxa_third_post_client.cpp",*sources,"-o",exe),
                   folder,maximum=180)
        raw=scope.exec("third-unit-"+label,(exe,),folder)
        need(sha256(raw).hexdigest()==evidence["third_host_unit"],"typed third host fixture changed")
        third_host_units[label]={"elf_sha256":digest(exe),"stdout_sha256":sha256(raw).hexdigest(),
                                 "terminal":raw.decode().strip()}
    scoped_host_units={}
    for label,flags in (("strict",()),("ubsan",("-fsanitize=undefined","-fno-sanitize-recover=undefined"))):
        exe=folder/("scoped-host-"+label)
        names=("dxa_scoped_post_client",)
        sources=tuple(host_dir/(n+".cpp") for n in names)
        scope.exec("compile-scoped-unit-"+label,("/usr/bin/g++","-std=c++17","-O2","-Wall","-Wextra",
                   "-Wconversion","-Wsign-conversion","-Wshadow","-Werror","-pedantic-errors",*flags,
                   "-I"+str(host_include),source/DV/"test_dxa_scoped_post_client.cpp",*sources,"-o",exe),
                   folder,maximum=180)
        raw=scope.exec("scoped-unit-"+label,(exe,),folder)
        need(sha256(raw).hexdigest()==evidence["scoped_host_unit"],"scoped client unit evidence changed")
        scoped_host_units[label]={"elf_sha256":digest(exe),"stdout_sha256":sha256(raw).hexdigest(),
                                  "terminal":raw.decode().strip()}
    inc=vr/"include"
    scope.exec("compile-driver",("/usr/bin/g++","-std=c++17","-O0","-Wall","-Wextra","-Werror","-pedantic",
               "-I"+str(obj),"-I"+str(host_include),"-isystem",inc,"-isystem",inc/"vltstd","-c",driver,"-o","driver.o"),folder,maximum=90)
    fragment=folder/"split-no-pch.mk"; fragment.write_text(prior["FRAGMENT"])
    need(digest(fragment)==prior["FRAGMENT_SHA"],"bad split recipe")
    archive=obj/(MODEL+"__ALL.a"); runtime=obj/"libverilated.a"
    scope.exec("compile-rtl",("/usr/bin/make","-C",obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",archive.name,runtime.name),folder,maximum=900)
    need(not any(p.name.endswith((".gch",".pch","__ALL.cpp")) for p in obj.iterdir()),"unexpected unity/PCH")
    dependencies={}
    for name,art in (("split",archive),("runtime",runtime)):
        with art.open("rb") as f: need(f.read(8)==b"!<thin>\n","unexpected archive form")
        rows=scope.exec(name+"-members",("/usr/bin/ar","t",art.relative_to(folder)),folder)
        need(sha256(rows).hexdigest()==evidence[name],"changed actual ordered object membership")
        for x in rows.decode().splitlines():
            p=(folder/x).resolve(strict=True)
            need(p.parent==obj and p.suffix==".o" and x not in dependencies,"unbound object role")
            dependencies[x]=sha256(p.with_suffix(".d").read_bytes().replace(os.fsencode(kit),b"@kit@")).hexdigest()
    doc(folder/"compiler-dependencies.json",dependencies)
    need(digest(folder/"compiler-dependencies.json")==evidence["dependencies"],"changed actual compiler closure")
    elf=folder/MODEL
    scope.exec("link",("/usr/bin/g++","driver.o",*host_objects,archive,runtime,"-pthread","-lpthread","-latomic","-o",elf),folder)
    with elf.open("rb") as f: need(f.read(4)==b"\x7fELF" and os.access(elf,os.X_OK),"no genuine configured ELF")
    modes={}
    selected_modes=('fifth-post-ok', 'fifth-post-host-error', 'fifth-ok', 'fifth-media', 'fifth-read-denied', 'fifth-prior-b-error', 'fourth-post-ok', 'fourth-post-host-error', 'fourth-ok', 'fourth-media', 'fourth-read-denied', 'third-ok', 'third-host-error', 'repeat-media', 'repeat-read-denied', 'warm-media', 'warm-cmp-error', 'lost-retire-control','post-debt-route-probe','checked-witness-veto','stage-observation-hold','stock-retire-observed','stock-nonreusable-observed','dispatch-observation-hold','wrong-lane-return-ready')
    if mounted_claim: selected_modes+=("retained-activation-claim",)
    for name in selected_modes:
        args=(name,"+p205-real-dispatch-hold") if name=="dispatch-observation-hold" else (name,)
        cmd=(elf,*args)
        raw=scope.exec(name,cmd,folder,maximum=90)
        h=sha256(raw).hexdigest()
        need(h==evidence["raw"][name],"fresh outcome differs from direct result")
        modes[name]={"stdout_sha256":h,"terminal":raw.decode().strip()}
    custody=shared["archive_phase"](scope,"mounted")
    unit_top="tb_p198_scoped_post_rearm_check"
    leaf=source/R/"dxa/v2/VX_dxa_v2_b2_scoped_post_rearm_check.sv"
    fixture=source/DV/(unit_top+".sv")
    iv=Path(a.iverilog).resolve(strict=True)
    oss=iv.parent.parent
    tool_roles={oss/k:h for k,h in evidence["iverilog_files"].items()}
    need(iv==oss/"bin/iverilog","Icarus launcher must belong to the pinned suite")
    checked(tool_roles)
    first=out/"isolated-verilator";first.mkdir()
    scope.exec("compile-rearm-check-native",(ver,"--binary","--timing","--assert","-Wall","--output-split","0",
       "-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++","--Mdir",first/"obj",
       "--top-module",unit_top,leaf,fixture),first,maximum=180)
    exe=first/"obj"/("V"+unit_top)
    first_raw=scope.exec("rearm-check-native",(exe,),first)
    test_outputs={"verilator":{"executable_sha256":digest(exe),"archive":shared["archive_phase"](scope,"isolated-verilator")}}
    second=out/"isolated-icarus";second.mkdir();(second/"obj").mkdir()
    bytecode=second/"obj/tags.vvp"
    built=scope.exec("compile-rearm-check-four-state",(iv,"-g2012","-Wall","-DP198_TRUE_FOUR_STATE","-s",unit_top,
       "-o",bytecode,leaf,fixture),second,maximum=90)
    need(not built,"unexpected Icarus compile diagnostics")
    second_raw=scope.exec("rearm-check-four-state",(oss/"bin/vvp",bytecode),second)
    test_outputs["icarus"]={"executable_sha256":digest(bytecode),"archive":shared["archive_phase"](scope,"isolated-icarus")}
    for label,raw in (("verilator",first_raw),("icarus",second_raw)):
        marker=raw.decode().splitlines()[0]
        need(marker==evidence["unit_markers"][label],"changed asserted rearm-check semantic result")
        test_outputs[label].update(marker=marker,stdout_sha256=sha256(raw).hexdigest())
    miter=out/"legacy-miter"; miter.mkdir()
    original_path=miter/"original.sv"
    fixed="909498b951ccf3e65ab4c0a209ecca891fa8f5ad"
    git=("/usr/bin/git","--no-optional-locks","-C",source)
    scope.exec("legacy-gold-ancestry",(*git,"merge-base","--is-ancestor",fixed,head),miter)
    original=scope.exec("legacy-gold-read",(*git,"show",fixed+":"+str(product_owners[1].relative_to(source))),miter)
    need(sha256(original).hexdigest()==evidence["legacy_golden"]["original"],"historical fixed owner changed")
    original_path.write_bytes(original)
    legacy_out=miter/"historical"; legacy_out.mkdir()
    old_writer_rev="3ddcd43274ed290abf8ee5622b67651d0b3432c9"
    scope.exec("legacy-writer-gold-ancestry",(*git,"merge-base","--is-ancestor",old_writer_rev,head),miter)
    original_writer=legacy_out/"cold.sv"
    original_writer.write_bytes(scope.exec("legacy-writer-gold-read",(*git,"show",
        old_writer_rev+":"+str(legacy_writer.relative_to(source))),miter))
    warm=miter/writer
    scope.exec("legacy-writer-gold-warm-only",(sys.executable,"-I","-S","-B",chooser,"--role","historical-writer",
        "--warm-projector",warm_projector,"--source",original_writer,"--out",warm),miter)
    scope.exec("legacy-reference-third-only",(sys.executable,"-I","-S","-B",
        source/DV/"project_p191_post_owners.py","--owner",original_path,"--writer",warm,"--out",legacy_out),miter)
    third_gold=(legacy_out/original_path.name).read_bytes()
    need(sha256(third_gold).hexdigest()==evidence["legacy_golden"]["third"]
         and digest(legacy_out/writer)=="4bac29bc9fd83285ab17354bb69538296c84ba134b19b23fddf25d7fe945e610",
         "historical third inputs changed")
    refs=[]
    ident=owner_names[1].encode()
    for label,raw in (("default",original),("third",third_gold)):
        mod=owner_names[1]+"_ref_"+label
        marker=b"module "+ident+b" "
        need(raw.count(marker)==1,"historical owner module was ambiguous")
        ref=miter/(mod+".sv"); ref.write_bytes(raw.replace(marker,b"module "+mod.encode()+b" ",1))
        refs.append(ref)
    test_top="tb_p199_scoped_post_owner_legacy_miter"
    scope.exec("compile-legacy-owner-miter",(ver,"--binary","--timing","--assert","-DASSERTIONS","-Wall",
        "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
        "--Mdir",miter/"obj","--top-module",test_top,leaf,*product_owners,*refs,source/DV/(test_top+".sv")),
        miter,maximum=180)
    miter_elf=miter/"obj"/("V"+test_top)
    miter_raw=scope.exec("legacy-owner-miter",(miter_elf,),miter)
    miter_marker=miter_raw.decode().splitlines()[0]
    need(miter_marker==evidence["legacy_miter_marker"],"legacy fixed owner equivalent samples changed")
    fixture=source/DV/(test_top+".sv")
    four=miter/"legacy.vvp"
    flags=(iv,"-g2012","-Wall","-DP199_TRUE_FOUR_STATE","-s",test_top)
    built=scope.exec("compile-legacy-miter-four",(*flags,"-o",four,leaf,*product_owners,*refs,fixture),miter)
    need(not built,"unexpected four-state miter diagnostics")
    four_raw=scope.exec("legacy-miter-four",(oss/"bin/vvp",four),miter)
    four_marker=four_raw.decode().splitlines()[0]
    need(four_marker==evidence["legacy_miter_four_marker"],"changed true four-state owner differential")
    inverse=miter/"inverse"; inverse.mkdir()
    old=product_owners[1].read_bytes()
    from_epoch=b".writer_result_epoch(booked_epoch_q)"
    to_epoch=b".writer_result_epoch(page_epoch)"
    need(old.count(from_epoch)==1 and to_epoch not in old,"inverse edit not uniquely bound")
    altered=inverse/product_owners[1].name; altered.write_bytes(old.replace(from_epoch,to_epoch,1))
    bytecode=inverse/"legacy.vvp"
    built=scope.exec("compile-legacy-epoch-inverse",(*flags,"-o",bytecode,leaf,product_owners[0],
        altered,*refs,fixture),miter)
    need(not built,"unexpected inverse miter diagnostics")
    inverse_raw=scope.exec("legacy-epoch-inverse",(oss/"bin/vvp",bytecode),miter,expected=1)
    need(evidence["legacy_inverse_fragment"].encode() in inverse_raw and b"Time: 85" in inverse_raw,
         "inverse did not fail specifically at owed old-page result readiness")
    miter_result={"marker":miter_marker,"stdout_sha256":sha256(miter_raw).hexdigest(),
                  "four_marker":four_marker,"four_stdout_sha256":sha256(four_raw).hexdigest(),
                  "four_bytecode_sha256":digest(four),"inverse_stdout_sha256":sha256(inverse_raw).hexdigest(),
                  "inverse_bytecode_sha256":digest(bytecode),
                  "elf_sha256":digest(miter_elf),"archive":shared["archive_phase"](scope,"legacy-miter")}
    debt_units={}
    debt_top="tb_p201_post_writer_debt_lane"
    debt_fixture=source/DV/(debt_top+".sv")
    vd=out/"debt-verilator"; vd.mkdir()
    scope.exec("compile-debt-native",(ver,"--binary","--timing","--assert","-DASSERTIONS","-Wall",
        "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
        "--Mdir",vd/"obj","--top-module",debt_top,debt_leaf,debt_fixture),vd,maximum=180)
    vexe=vd/"obj"/("V"+debt_top)
    vraw=scope.exec("debt-native",(vexe,),vd)
    debt_units["verilator"]={"binary_sha256":digest(vexe),"archive":shared["archive_phase"](scope,"debt-verilator")}
    ud=out/"debt-icarus"; ud.mkdir(); (ud/"obj").mkdir()
    vvp=ud/"obj/lane.vvp"
    report=scope.exec("compile-debt-four",(iv,"-g2012","-Wall","-DP201_TRUE_FOUR_STATE","-s",debt_top,
        "-o",vvp,debt_leaf,debt_fixture),ud)
    need(not report,"unexpected true four-state lane diagnostics")
    uraw=scope.exec("debt-four",(oss/"bin/vvp",vvp),ud)
    debt_units["icarus"]={"binary_sha256":digest(vvp),"archive":shared["archive_phase"](scope,"debt-icarus")}
    for label,raw in (("verilator",vraw),("icarus",uraw)):
        terminal=raw.decode().splitlines()[0]
        need(terminal==evidence["debt_units"][label],"changed writer debt unit terminal")
        debt_units[label].update(marker=terminal,stdout_sha256=sha256(raw).hexdigest())

    witness_unit=out/"witness-unit"; witness_unit.mkdir()
    witness_top="tb_p202_checked_ledger_witness"
    witness_fixture=witness_unit/(witness_top+".sv")
    scope.exec("project-witness-unit",(sys.executable,"-I","-S","-B",witness_project,"--role","unit",
        "--source",source/DV/"tb_p189_generation_drain_ledger.sv","--out",witness_fixture),witness_unit)
    need(digest(witness_fixture)==evidence["witness_fixture"],"changed exact isolated checked witness fixture")
    scope.exec("compile-witness-unit",(ver,"--binary","--timing","--assert","-DASSERTIONS","-Wall",
        "--output-split","0","-j","1","-MAKEFLAGS","OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++",
        "--Mdir",witness_unit/"obj","--top-module",witness_top,checked_ledger,witness_fixture),
        witness_unit,maximum=180)
    unit_elf=witness_unit/"obj"/("V"+witness_top)
    unit_raw=scope.exec("witness-unit",(unit_elf,),witness_unit)
    unit_marker=unit_raw.decode().splitlines()[0]
    need(unit_marker==evidence["witness_unit"],"changed checked witness fixture terminal")
    isolated={"marker":unit_marker,"binary_sha256":digest(unit_elf),"stdout_sha256":sha256(unit_raw).hexdigest(),
              "archive":shared["archive_phase"](scope,"witness-unit")}

    inverse=out/"inverse-mounted"; inverse.mkdir()
    inv_obj=inverse/"obj"
    orig=shared_writer; changed=inverse/orig.name
    old=orig.read_bytes()
    saved=b"wire writer_result_ready = |(debt_lane & result_ready);"
    live=b"wire writer_result_ready = |(selected_lane & result_ready);"
    need(old.count(saved)==1 and live not in old,"causal inverse is not one exact site")
    changed.write_bytes(old.replace(saved,live,1))
    need(digest(changed)==evidence["shared_inverse_source"],"wrong exact inverse board")
    icmd=tuple(inv_obj if a==obj else changed if a==orig else a for a in main_command)
    need(sum(a!=b for a,b in zip(icmd,main_command,strict=True))==2,"inverse command only changes object root and shared writer module")
    diagnostics=scope.exec("translate-shared-inverse",icmd,inverse,maximum=180)
    warning.check_stock_diagnostics(diagnostics.decode())
    inv_loads={changed if p==orig else p: digest(changed) if p==orig else h for p,h in loads.items()}
    doc(inverse/"actual-opens.json",roles_for(icmd,inv_obj,inv_loads,open_count))
    need(digest(inv_obj/(MODEL+".h"))==evidence["header"],"inverse consumer ABI shifted")
    inv_a=inv_obj/(MODEL+"__ALL.a"); inv_rt=inv_obj/"libverilated.a"
    scope.exec("compile-shared-inverse",("/usr/bin/make","-C",inv_obj,"-j1","-f",MODEL+".mk","-f",fragment,
        "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
        "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",inv_a.name,inv_rt.name),inverse,maximum=900)
    inv_elf=inverse/MODEL
    scope.exec("link-shared-inverse",("/usr/bin/g++",folder/"driver.o",*host_objects,inv_a,inv_rt,
        "-pthread","-lpthread","-latomic","-o",inv_elf),inverse)
    inv_raw=scope.exec("shared-inverse",(inv_elf,"wrong-lane-return-ready"),inverse,expected=1,maximum=90)
    need(sha256(inv_raw).hexdigest()==evidence["shared_inverse_raw"]
         and evidence["shared_inverse_fragment"].encode() in inv_raw
         and b"P206_SHARED_POST_WRITER_PASS" not in inv_raw,"live lane did not fail the unowned ready veto")
    inv_result={"binary_sha256":digest(inv_elf),"stdout_sha256":sha256(inv_raw).hexdigest(),
        "source_sha256":digest(changed),"archive":shared["archive_phase"](scope,"inverse-mounted")}
    checked(inv_loads)
    claim_inverse=None
    if mounted_claim:
        negate=out/"claim-inverse"; negate.mkdir()
        neg_obj=negate/"obj"
        altered=negate/route_claim.name
        source_bytes=route_claim.read_bytes()
        required=b"        && (activate_report_activated === 1'b1)\n"
        need(source_bytes.count(required)==1,"retained activation inverse must alter one exact predicate")
        altered.write_bytes(source_bytes.replace(required,b"",1))
        need(digest(altered)==evidence["claim_inverse_source"],"unexpected route inverse bytes")
        alter_cmd=tuple(neg_obj if x==obj else altered if x==route_claim else x for x in main_command)
        need(sum(x!=y for x,y in zip(alter_cmd,main_command,strict=True))==2,"unexpected claim inverse argv")
        output=scope.exec("translate-claim-inverse",alter_cmd,negate,maximum=180).decode()
        unused=f"%Warning-UNUSEDSIGNAL: {altered}:13:17: Signal is not used: 'activate_report_activated'"
        need(output.count(unused)==1 and output.count("%Warning-UNUSEDSIGNAL:")==1,
             "changed known test-only lost-witness warning")
        before,tail=output.split(unused)
        note,footer=tail.split("- V e r i l a t i o n   R e p o r t:",1)
        need("initial_scoped_writer_route" in note and "%Warning-" not in note and "%Error" not in note,
             "unexpected warning embedded in witness inversion")
        warning.check_stock_diagnostics(before+"- V e r i l a t i o n   R e p o r t:"+footer)
        changed_loads={altered if p==route_claim else p:digest(altered) if p==route_claim else h for p,h in loads.items()}
        doc(negate/"actual-opens.json",roles_for(alter_cmd,neg_obj,changed_loads,open_count))
        need(digest(neg_obj/(MODEL+".h"))==evidence["header"],"route inverse ABI changed")
        a_obj=neg_obj/(MODEL+"__ALL.a"); rt=neg_obj/"libverilated.a"
        scope.exec("compile-claim-inverse",("/usr/bin/make","-C",neg_obj,"-j1","-f",MODEL+".mk","-f",fragment,
            "VM_DEFAULT_RULES=0","VM_PARALLEL_BUILDS=1","OBJCACHE=","CXX=/usr/bin/g++","LINK=/usr/bin/g++",
            "AR=/usr/bin/ar --thin","OPT_FAST=-O0","OPT_SLOW=-O0",a_obj.name,rt.name),negate,maximum=900)
        elf_inv=negate/MODEL
        scope.exec("link-claim-inverse",("/usr/bin/g++",folder/"driver.o",*host_objects,a_obj,rt,
            "-pthread","-lpthread","-latomic","-o",elf_inv),negate)
        raw=scope.exec("claim-inverse",(elf_inv,"retained-activation-claim"),negate,expected=1,maximum=90)
        need(sha256(raw).hexdigest()==evidence["claim_inverse_raw"] and b"P208_ROUTE_CLAIM_PASS" not in raw,
             "inverse did not expose premature actual claim")
        claim_inverse={"binary_sha256":digest(elf_inv),"stdout_sha256":sha256(raw).hexdigest(),
             "source_sha256":digest(altered),"archive":shared["archive_phase"](scope,"claim-inverse")}
        checked(changed_loads)
    word_plan=source/R/"dxa/v2/VX_dxa_v2_b2_qualified_tail_word_plan.sv"
    cold=out/"cold-standalone"; cold.mkdir()
    cold_build=build/"sim/dxa_guarded"
    state=cold/"obj"; cold_exe=cold_build/"dxa-guarded-sim"
    need(not state.exists() and not cold_exe.exists(),"cold standalone must be freshly built")
    p170=runpy.run_path(str(source/DV/"run_p170_standalone_guarded_sim.py"))
    cold_tools={Path(n).resolve(strict=True):h for n,h in p170["EVIDENCE"]["extra_native"].items()}
    checked(cold_tools)
    scope.exec("compile-cold-standalone",("/usr/bin/make","--no-print-directory","-C",cold_build,
        "DXA_GUARDED_WIDE=0",f"STATE={state}",f"W16_VERILATOR={ver}",
        "CXX=/usr/bin/g++","AR=/usr/bin/ar","all"),cold,maximum=240)
    need(re.match(rb"Verilator 5\.050(?:\s|$)",(state/"version.log").read_bytes()),"cold translator version changed")
    warning.check_stock_diagnostics((state/"translate.log").read_text())
    cold_spec=source/"sim/common/dxa_guarded/rtl_sources.list"
    cold_frontier=[source/n for n in data["cold_order"]]
    need(cold_spec.read_text().splitlines()==data["cold_order"]
         and len(cold_frontier)==len(set(cold_frontier))==55,"changed cold source list")
    cold_loads={stem[k]/n:h for k,n,h in data["cold_opened"]}
    cold_obj=state/"obj"
    cold_model="VVX_dxa_guarded_sim_top"
    record=cold_obj/(cold_model+"__verFiles.dat")
    rows=record.read_text().splitlines()
    commands=[shlex.split(row) for row in rows if row.startswith("C ")]
    expected=["--cc","--output-split","20000","--Mdir",str(cold_obj),"--language","1800-2012",
        "--assert","-Wall","-Wno-fatal","-DASSERTIONS","-DSIMULATION","-DNDEBUG","-DVX_CFG_XLEN=64","-DVX_CFG_XLEN_64",
        *("-I"+str(p) for p in (build/"hw",rtl,rtl/"mem",rtl/"libs",rtl/"cp")),
        str(source/"hw/unittest/verilator.vlt.in"),"--top-module","VX_dxa_guarded_sim_top",*map(str,cold_frontier)]
    need(len(commands)==1 and len(commands[0])==2 and shlex.split(commands[0][1])==expected,
         "actual cold standalone command did not match the tracked order")
    cold_actual={}
    for row in rows:
        if not row.startswith("S "): continue
        fields=shlex.split(row); need(len(fields)==9 and fields[1].isdigit(),"invalid cold actual open")
        f=Path(fields[-1])
        need(f in cold_loads and f not in cold_actual and f.stat().st_size==int(fields[1]),"unbound cold role")
        cold_actual[f]=digest(f)
    need(cold_actual==cold_loads and len(cold_actual)==87,"cold frontend closure changed")
    need(all(f in cold_frontier and f in cold_actual for f in (word_plan,scoped_writer,legacy_writer,
             raw_stage_host,cold_guard,source/bank_role)),"actual cold standalone did not open all tracked disabled observer roles")
    doc(cold/"actual-opens.json",{str(f):h for f,h in cold_actual.items()})
    result=cold/"cli"
    cli_result=scope.exec("cold-standalone-cli",(sys.executable,"-I","-S","-B",source/DV/"test_dxa_guarded_sim_cli.py",
        "--simulator",cold_exe,"--out",result),cold,maximum=180)
    need(cli_result==b"PASS p170_standalone_guarded_sim checks=275 runs=7\n","cold real file-fed behavior changed")
    cli_files={f.name:digest(f) for f in result.iterdir()}
    p184=runpy.run_path(str(source/DV/"run_p184_standalone_modeled_ecc.py"))
    need(cli_files==p184["EVIDENCE"]["cli_files"],"cold actual file inputs or run outputs differ from ECC-era baseline")
    shutil.copyfile(cold_exe,cold/cold_exe.name)
    cold_result={"ordered_hdl":len(cold_frontier),"actual_opens":len(cold_actual),"elf_sha256":digest(cold_exe),
        "cli_marker":cli_result.decode().strip(),"cli_files":cli_files,"archive":shared["archive_phase"](scope,"cold-standalone")}
    checked(cold_tools|cold_loads)
    checked(tool_roles)
    need(prior["checkout"](scope,source,roles,"after")==head,"exact source changed after build")
    checked(repo_files|loads|tool_files|support)
    checked({p.resolve(strict=True):h for p,h in native_files.items()})
    doc(out/"summary.json",{"outcome":"pass","checkout_head":head,"steps":scope.steps,"modes":modes,
         "ordered_hdl":len(frontier),"actual_opens":len(loads),"actual_compiler_dependencies":len(dependencies),
         "binary_sha256":digest(elf),"host_objects":{p.name:digest(p) for p in host_objects},"host_units":host_units,"third_host_units":third_host_units,"scoped_host_units":scoped_host_units,"rearm_units":test_outputs,"legacy_miter":miter_result,"debt_units":debt_units,"shared_inverse":inv_result,"witness_unit":isolated,
         "cold_standalone":cold_result, "claim_inverse":claim_inverse,
         "custody":custody,"storage":{"initial_available_bytes":scope.start,
         "minimum_sampled_available_bytes":scope.min_free,"maximum_sampled_artifact_bytes":scope.peak}})
    print(f"{profile} configured evidence: {out/'summary.json'}")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for n in ("source-root","build-root","out-dir","verilator","verilator-root","iverilog"): p.add_argument("--"+n,required=True)
    profiles=p.add_mutually_exclusive_group()
    profiles.add_argument("--mapped-ingress-chain",action="store_true")
    profiles.add_argument("--initial-scoped-claim",action="store_true")
    profiles.add_argument("--handoff-post-transport",action="store_true")
    try: run(p.parse_args())
    except (ValueError,OSError,RuntimeError) as e:
        print(f"P206 failed: {e}",file=sys.stderr)
        raise SystemExit(1)
