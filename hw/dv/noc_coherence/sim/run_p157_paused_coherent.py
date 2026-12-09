#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the optional coherent between-round pause/resume witness."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
DV="hw/dv/noc_coherence/sim/"
P156=DV+"run_p156_coherent_repair.py"
LEAF="hw/rtl/hbm3e/VX_hbm3e_rs_patrol_pause_owner.sv"
CADENCE="p157-cadence/VX_hbm3e_rs_background_paused_span_owner.sv"
PROFILE="p2_guarded_rs_single_die_paused_top"
TOP="tb_"+PROFILE
PRODUCT="p157-product/VX_"+PROFILE+".sv"
BOARD="p157-board/"+TOP+".sv"
DRIVER="p157-driver/"+TOP+".cpp"
CADENCE_RECIPE=DV+"derive_p157_paused_cadence.py"
COHERENT_RECIPE=DV+"derive_p157_paused_coherent.py"
DRIVER_RECIPE=DV+"derive_p157_paused_driver.py"
PINS={
  P156:"884c467e4441a40b382a27d1ad635d238222f563a4b1c6b4494e72eda17ba86b",
  LEAF:"2ded87a3a52fce7323c3910504dd1c9ece0989f040d6b167b7a0d65b0a678bba",
  CADENCE_RECIPE:"b1c215665caca6667b13340300442d174a96e2a1a6754a8c34c771f9b8ec88e7",
  COHERENT_RECIPE:"161f614509c509c84b1264944d4501f0c324304cd56739db37c358cc8b760931",
  DRIVER_RECIPE:"aa71ae20dd3ee0fcc9a85c7b02dd8f56f790b91fba61876bc30e771991bb4611",
  CADENCE:"90ff9b22fc00519835057dc710d72755085da6bd6493c2c2f596e56c87121d6b",
  PRODUCT:"9095a4eeaf78109e3a32a0997e1f78d5ca9096cc9d0451e79bc0a5ab08629094",
  BOARD:"dd3682a81549c7af1b008bf44a70c5e3dd97ef59e3366371ca0462dba6822905",
  DRIVER:"0b1e9bb74c774cf89ee42ee6b467ed585c004e266eb1ca42e054200b6fbd3e49",
}
# Filled only from successfully executed and archived P157 direct evidence.
DIRECT = {
    "compiler_dependency_count": 167,
    "compiler_prerequisite_ledger_sha256": "68264e61e14670fc11931a8270137654fb7c86e6a08c5df68317f9940cdfc18e",
    "header_sha256": "94eb50d54bc8e98f82616c4d901851b130d7ecd4813bfeb155cf1d4e59ad2e27",
    "mode_sha256": "d719ef91d50462eb52141fd7d810b08b257a4abbb2921163bf6adf69ee89228d",
    "ordered_hdl_sha256": "f802df50b88c1fa89069199890b939fa032789e36d0a84cc4809b66d415da09d",
    "thin_member_count": 164,
    "verilator_opened_count": 139,
    "verilator_opened_ledger_sha256": "e8f08b3a0c15c1bc57eea844c874f59b1a9f64a31d7a5fb37213329429669905"
}


def require(ok,why):
    if not ok:
        raise ValueError(why)


def run(args,out,report):
    require(isinstance(DIRECT,dict),"direct native proof is not sealed")
    tracked_roles=(P156,LEAF,CADENCE_RECIPE,COHERENT_RECIPE,DRIVER_RECIPE)
    overlays={role:ROOT/role for role in tracked_roles}
    for role, path in overlays.items():
        require(path.resolve(strict=True)==path and path.is_file() and
                sha256(path.read_bytes()).hexdigest()==PINS[role],"tracked pause source changed: "+role)
    p=overlays[P156]
    p156={"__file__":str(p),"__name__":"_p157_pinned_p156"}
    exec(compile(p.read_bytes(),str(p),"exec",dont_inherit=True),p156)
    previous=out/"previous"
    previous.mkdir()
    p155,ctx=p156["stock_context"](args,previous,report)
    p154,plan,old,span,git,head,tracked,project,commands,tools,toolpins,files,ancestor=ctx
    self=Path(__file__).resolve()
    tracked=tracked|overlays|{self.relative_to(ROOT).as_posix():self}
    before=tuple("git-"+what+"-before" for what in ("root","head","status","index"))
    after=tuple("git-"+what+"-after" for what in ("root","head","status","index"))
    stages=(*before,"derive-stock-cadence","derive-stock-coherent","derive-stock-driver",
            "derive-pause-cadence","derive-pause-coherent","derive-pause-driver",
            "verilator-version","lint","translate","driver-syntax","compile-split","list-thin-archive",
            "simulate-mounted",*after)
    old.update(TOP=TOP,MODEL="V"+TOP,DRIVER=DRIVER,PLAN=stages)
    gate=old["Gate"](out,report,span)
    require(old["checkout"](gate,git,tracked,"before")==head,"source changed before paused profile")
    report["checkout_head"]=head
    root=out/"derived"
    root.mkdir()
    original=p156["derive_partitioned"](p155,ancestor,root,gate,commands[4])
    src={role:root/role for role in (CADENCE,PRODUCT,BOARD,DRIVER)}
    src[BOARD]=src[PRODUCT].parent/src[BOARD].name
    gate.step("derive-pause-cadence",(commands[4],"-B",overlays[CADENCE_RECIPE],
              "--stock-cadence",original[p155["CADENCE"]],"--pause-owner",overlays[LEAF],"--out-dir",src[CADENCE].parent))
    gate.step("derive-pause-coherent",(commands[4],"-B",overlays[COHERENT_RECIPE],
              "--stock-product",original[p155["PRODUCT"]],"--stock-board",original[p155["BOARD"]],
              "--paused-cadence",src[CADENCE],"--pause-owner",overlays[LEAF],"--out-dir",src[PRODUCT].parent))
    gate.step("derive-pause-driver",(commands[4],"-B",overlays[DRIVER_RECIPE],
              "--source",original[p155["DRIVER"]],"--out-dir",src[DRIVER].parent))
    require(all(p156["digest_file"](path)==PINS[role] for role,path in src.items()),"pause source drifted")
    order=tuple(plan["hdl_order"])
    require(order[-2:]==(old["PRODUCT"],old["BOARD"]),"changed original coherent route")
    hdl=(*order[:-2],p154["LEAF_ROLE"],p155["SELECTOR"],LEAF,CADENCE,PRODUCT,BOARD)
    require(len(hdl)==len(set(hdl))==121,"unexpected optional pause HDL roles")
    probes=ancestor|original
    expected=old["stamp"](probes)
    files=files|tracked|original|src|{role:Path(plan["hdl_order"][role]["path"]) for role in order[:-2]}
    p156["verify_native"](gate,ctx,files,hdl,TOP,DRIVER,DIRECT,(("simulate-mounted",(),DIRECT["mode_sha256"]),))
    require(old["checkout"](gate,git,tracked,"after")==head and tuple(gate.steps)==stages and
            old["stamp"](probes)==expected,"incomplete or stale measured pause proof")
    project.postflight()


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--out-dir",type=Path,required=True)
    p.add_argument("--verilator",default="verilator")
    p.add_argument("--make",default="make")
    args=p.parse_args()
    out=args.out_dir.resolve()
    require(out.is_dir() and not out.is_relative_to(ROOT) and not any(out.iterdir()),"expected empty out-of-tree directory")
    report={"target":"wave16-p2-guarded-rs-paused","steps":{},"storage":{}}
    try:
        run(args,out,report)
    except (KeyError,ValueError,OSError,RuntimeError) as e:
        report.update(outcome="fail",detail=str(e))
    else:
        report["outcome"]="pass"
    (out/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(f"P157 mounted evidence: {out/'summary.json'}")
    return int(report["outcome"]!="pass")


if __name__=="__main__":
    raise SystemExit(main())
