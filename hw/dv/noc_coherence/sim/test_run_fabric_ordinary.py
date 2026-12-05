# SPDX-License-Identifier: Apache-2.0
"""Mocked portable ordinary-runner checks. Does not run a tool or instantiate an RTL model."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import importlib.util

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("run_fabric_ordinary", HERE/"run_fabric_ordinary.py")
r=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(r)


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.out=self.root/"new-run"

    def test_manifest_and_exact_argv_shape(self):
        m=r.read_manifest()
        p=r.shape(self.out,self.root/"verilator",self.root/"make",m)
        a=p["frontend"]["argv"]
        self.assertEqual([s for s in a if s.endswith(".sv")],
                         [str(self.out/"repo"/q) for q in m["rtl_order"]])
        self.assertEqual(a[-2:],[str(self.out/"repo"/r.SIM/"p2_golden_ref.cpp"),
                                 str(self.out/"component/tb_clean_native.cpp")])
        self.assertEqual(next(s for s in a if s.startswith("-I")),"-I"+str(self.out/"config"))
        self.assertEqual([p[k]["timeout_s"] for k in r.TAGS],[120,240,60])
        self.assertEqual(p["build"]["argv"][-3:],["-j1","-f","VVX_p2_coherent_soc_top.mk"])
        self.assertEqual(p["ordinary"]["argv"],[str(self.out/"sim_ordinary")])
        self.assertTrue({"--assert","-DASSERTIONS","-DSIMULATION"}.issubset(a))
        self.assertEqual(len(m["verilator_sources"]),119)
        obj=Path(p["build"]["cwd"])
        self.assertEqual(Path(a[a.index("--Mdir")+1]),obj)
        aliases=[r.expand(x,{"out":self.out}) for x in m["cpp_dependencies"]["tb_clean_native.d"]
                 if x.endswith("/"+r.STEM+".h")]
        self.assertEqual(aliases,[obj/(r.STEM+".h")])
        self.assertFalse(self.out.exists())

    def test_cli_default_never_executes_and_run_is_explicit(self):
        args=["--config-dir","/cfg","--out-dir","/other","--verilator","/bin/verilator",
              "--verilator-root","/kit","--make","/bin/make"]
        with (mock.patch.object(r,"build_plan",return_value={"source_inputs":[]}),
              mock.patch.object(r,"execute",return_value={"status":"captured_unvalidated"}) as execute,
              contextlib.redirect_stdout(io.StringIO()) as out):
            r.main(args)
            self.assertEqual(json.loads(out.getvalue())["status"],"cold_plan_only")
            execute.assert_not_called()
            r.main(args+["--run"])
            execute.assert_called_once()
        self.assertFalse(self.out.exists())

    def test_path_rejections_are_fail_closed(self):
        protected=self.root/"repo"
        protected.mkdir()
        (self.root/"alias").symlink_to(protected,target_is_directory=True)
        broken=self.root/"broken"
        broken.symlink_to(self.root/"uncreated")
        for p in [self.root/"bad $name",self.root/"with space",self.root/"foo:make",protected/"in-tree",broken,
                  self.root/"alias/child",f"{self.root}/xx/../yy", "relative"]:
            with self.subTest(p=p),self.assertRaises(ValueError):
                r.out_path(p,[protected])
        self.assertEqual(r.out_path(self.out,[protected]),self.out)

    def test_alternate_repo_cannot_write_into_script_checkout(self):
        actual=self.root/"own"
        elsewhere=self.root/"other"
        tool=self.root/"tool"/"bin"
        kit=tool.parent/"share"/"verilator"
        cfg=self.root/"cfg"
        for d in (actual/"hw/dv/noc_coherence/sim", elsewhere, tool, kit, cfg):
            d.mkdir(parents=True)
        for name in ("verilator", "make"):
            p=tool/name
            p.touch(mode=0o700)
        with mock.patch.object(r,"HERE",actual/"hw/dv/noc_coherence/sim"):
            with self.assertRaisesRegex(ValueError,"output must be outside"):
                r.build_plan(elsewhere,cfg,actual/"fresh",tool/"verilator",kit,tool/"make")
        self.assertFalse((actual/"fresh").exists())

    def test_resolved_compiler_plus_allowed_only_for_host_readback(self):
        compiler=self.root/"x86_64-linux-gnu-g++-14"
        compiler.write_bytes(b"compiler placeholder")
        compiler.chmod(0o700)
        with self.assertRaisesRegex(ValueError,"Make-safe"):
            r.regular(compiler,executable=True)
        self.assertEqual(r.regular(compiler,executable=True,host=True),compiler)

    def test_disk_floor_blocks_before_install(self):
        with mock.patch.object(r.shutil,"disk_usage",return_value=SimpleNamespace(free=2**30)):
            with self.assertRaisesRegex(ValueError,"less than 2 GiB"):
                r.install({"out":str(self.out),"minimum_start_free_bytes":2*2**30})
        self.assertFalse(self.out.exists())

    def test_explicit_kit_must_match_actual_launcher_neighbors(self):
        home=self.root/"tool"
        (home/"bin").mkdir(parents=True)
        kit=home/"share"/"verilator"
        kit.mkdir(parents=True)
        alternate=self.root/"alternate"
        alternate.mkdir()
        resolved=home/"bin"/"verilator"
        r.bind_declared_kit(resolved,kit)
        with self.assertRaisesRegex(ValueError,"adjacent canonical kit"):
            r.bind_declared_kit(resolved,alternate)

    def test_disk_floor_rechecks_after_install(self):
        big=SimpleNamespace(free=3*2**30)
        low=SimpleNamespace(free=2**30)
        plan={"out":str(self.out),"minimum_start_free_bytes":2*2**30,
              "source_inputs":[],"empty_include_dirs":[]}
        with (mock.patch.object(r.shutil,"disk_usage",side_effect=[big,low]),
              mock.patch.object(r,"verify_installed")):
            with self.assertRaisesRegex(ValueError,"after sparse install"):
                r.install(plan)

    def test_changed_frontend_fails_before_build(self):
        self.out.mkdir()
        for n in ("obj","trace"):
            (self.out/n).mkdir(mode=0o700)
        plan={"out":str(self.out)}
        with (mock.patch.object(r,"install",return_value=self.out),
              mock.patch.object(r,"verify_installed"),
              mock.patch.object(r,"verify_frontend",side_effect=["sealed","changed"]),
              mock.patch.object(r,"phase",return_value={}) as phase):
            with self.assertRaisesRegex(ValueError,"changed before phase"):
                r.execute(plan)
        self.assertEqual(phase.call_count,1)

    def test_exact_digest_and_symlink_checks(self):
        a=self.root/"ordinary-source"
        b=self.root/"source-alias"
        a.write_bytes(b"reviewed ordinary component")
        b.symlink_to(a)
        expected=r.fact(a)
        with self.assertRaisesRegex(ValueError,"symlinked"):
            r.exact(b,expected)
        a.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"pinned input changed"):
            r.exact(a,expected)

    def phase_fixture(self):
        self.out.mkdir(mode=0o700)
        (self.out/"phases").mkdir(mode=0o700)
        stages=r.shape(self.out,self.root/"verilator",self.root/"make",r.read_manifest())
        return {"out":str(self.out),"stages":stages,"minimum_phase_free_bytes":1,
                "environment":{"PATH":"/usr/bin:/bin","LC_ALL":"C"}}

    def test_clean_phase_argv_and_exec_receipt_with_mock_only(self):
        plan=self.phase_fixture()
        proc=mock.Mock(pid=12345)
        proc.wait.return_value=0
        with mock.patch.object(r.subprocess,"Popen",return_value=proc) as popen:
            status=r.phase(plan,"test-id","frontend")
        self.assertEqual(status["returncode"],0)
        self.assertFalse(status["timed_out"])
        popen.assert_called_once()
        args,opts=popen.call_args
        self.assertEqual(args[0],plan["stages"]["frontend"]["argv"])
        self.assertEqual(opts["env"],{"PATH":"/usr/bin:/bin","LC_ALL":"C"})
        self.assertFalse(opts["shell"])
        self.assertTrue(opts["start_new_session"])
        self.assertEqual(json.loads((self.out/"phases/frontend/process.json").read_text()),status)

    def test_timed_out_group_is_stopped_and_never_accepted(self):
        plan=self.phase_fixture()
        proc=mock.Mock(pid=12345)
        proc.wait.side_effect=[subprocess.TimeoutExpired("synthetic",120),-9]
        with (mock.patch.object(r.subprocess,"Popen",return_value=proc),mock.patch.object(r.os,"killpg") as kill):
            with self.assertRaisesRegex(ValueError,"no retry"):
                r.phase(plan,"test-id","frontend")
        kill.assert_called_once_with(12345,r.signal.SIGKILL)
        status=json.loads((self.out/"phases/frontend/process.json").read_text())
        self.assertEqual(status["returncode"],-9)
        self.assertTrue(status["timed_out"])

    def test_execute_never_skips_failed_frontend(self):
        plan=self.phase_fixture()
        with (mock.patch.object(r,"install",return_value=self.out),
              mock.patch.object(r,"verify_installed"),
              mock.patch.object(r,"phase",side_effect=ValueError("synthetic failure")) as phase):
            (self.out/"obj").mkdir(mode=0o700)
            with self.assertRaisesRegex(ValueError,"synthetic failure"):
                r.execute(plan)
        phase.assert_called_once()
        self.assertEqual(phase.call_args.args[-1],"frontend")
        self.assertFalse((self.out/"capture.json").exists())

    def test_trace_contract_is_read_only_capture_artifacts(self):
        plan=self.phase_fixture()
        trace=self.out/"trace"
        trace.mkdir(mode=0o700)
        phase=self.out/"phases/ordinary"
        phase.mkdir(mode=0o700)
        start=time.time_ns()-10**9
        for n,s in ({trace/x:b'{"fixture":"not native evidence"}\n' for x in r.TRACE_LIMITS}
                    | {phase/"stdout.log":b"CLEAN_NATIVE_TRACE_COMPLETE measured_edges=1\n",
                       phase/"stderr.log":b""}).items():
            n.write_bytes(s)
            n.chmod(0o600)
        actual=r.capture_trace(plan,{"started_ns":start,"finished_ns":time.time_ns()+10**9})
        self.assertEqual(set(actual),set(r.TRACE_LIMITS))
        self.assertTrue(all(set(v)=={"bytes","sha256"} for v in actual.values()))
        (trace/"extra").touch()
        with self.assertRaisesRegex(ValueError,"artifact set"):
            r.capture_trace(plan,{"started_ns":start,"finished_ns":time.time_ns()+10**9})

    def test_manifest_keeps_config_and_stress_out_of_frontend_source_receipt(self):
        shape=r.read_manifest()
        self.assertEqual(len(shape["cpp_dependencies"]),4)
        names=set(shape["verilator_sources"])
        self.assertNotIn("out/repo/hw/dv/noc_coherence/sim/tb_dual_die_mesh_stress.cpp",names)
        self.assertNotIn("out/config/VX_config.vh",names)


if __name__=="__main__":
    unittest.main()
