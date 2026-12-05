# SPDX-License-Identifier: Apache-2.0
"""Host-only dispatcher contract for the pre-existing seven DV targets."""
import builtins
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

SIM = Path(__file__).resolve().parent
SIM_TARGETS = ("noc_router", "noc_mesh", "l2_slc_datapath", "moesi_coherence", "ucie_d2d_link",
               "dual_die_mesh_stress", "p2_sva_integration")
LINT_TARGETS = ("noc_router", "noc_mesh", "l2_slc_datapath", "l2_moesi_cluster", "ucie_d2d_link",
                "p2_coherent_soc", "p2_coh_sva_wrap")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {name: module}):
        spec.loader.exec_module(module)
    return module


def imports_except(*blocked):
    original = builtins.__import__

    def import_only(name, *args, **kwargs):
        if name.split(".")[0] in blocked:
            raise AssertionError(f"unexpected sibling import: {name}")
        return original(name, *args, **kwargs)
    return mock.patch("builtins.__import__", side_effect=import_only)


class DefaultSeven(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for api in ("Popen", "run"):
            self.stack.enter_context(mock.patch(f"subprocess.{api}",
                                                side_effect=AssertionError("native tool in mock-only test")))
        temp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.root = Path(temp)

    def dispatch(self, args):
        with imports_except("run_fabric_ordinary", "ordinary_result", "verify", "test_run_fabric_ordinary"):
            d = load(SIM/"run_dv.py", "_stock_dv_contract")
            self.assertEqual(tuple(d.SIM_TARGETS), SIM_TARGETS)
            self.assertEqual(tuple(d.LINT_TARGETS), LINT_TARGETS)
            self.assertEqual([d.SIM_TARGETS[x]["tb"] for x in SIM_TARGETS],
                             [f"tb_{x}.cpp" for x in SIM_TARGETS])
            self.assertEqual(d.SIM_TARGETS["dual_die_mesh_stress"]["top"], "VX_p2_coherent_soc_top")
            d.DEFAULT_OUT_DIR = self.root/"evidence"
            lint = self.stack.enter_context(mock.patch.object(d, "run_lint", side_effect=lambda key,*a,**k:
                                                   {"target":key,"returncode":0,"verdict":"PASS"}))
            sim = self.stack.enter_context(mock.patch.object(d, "run_sim", side_effect=lambda key,*a,**k:
                                                   {"target":key,"returncode":0,"verdict":"PASS","checks_passed":1}))
            self.stack.enter_context(mock.patch.object(d, "_resolve_verilator", return_value="mock-verilator"))
            for check in ("_generated_config_dir", "_reject_config_cleanup_overlap"):
                self.stack.enter_context(mock.patch.object(d, check,
                                     side_effect=AssertionError("legacy default must not validate an override")))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", [str(SIM/"run_dv.py"),*args]), redirect_stdout(out), redirect_stderr(err):
                rc=d.main()
        return d, lint, sim, rc, err.getvalue()

    def check_sim(self, module, mock_sim, build):
        self.assertEqual(mock_sim.call_args_list, [
            mock.call(key,"mock-verilator",build,False,config_dir=module.BUILD_CFG_HW) for key in SIM_TARGETS])
        data=json.loads((module.DEFAULT_OUT_DIR/"sim_results.json").read_text())
        self.assertEqual([r["target"] for r in data["targets"]], list(SIM_TARGETS))
        self.assertEqual((data["schema_version"], data["overall_verdict"], data["total_checks_passed"]), (1,"PASS",7))

    def test_sim_all_uses_only_original_seven(self):
        build=self.root/"build"
        mod,lint,sim,rc,err=self.dispatch(["--sim-only","--test","all","--build-dir",str(build)])
        self.assertEqual((rc,err),(0,""))
        lint.assert_not_called()
        self.assertFalse((mod.DEFAULT_OUT_DIR/"lint_results.json").exists())
        self.check_sim(mod,sim,build)

    def test_no_arguments_keep_legacy_lint_and_sim(self):
        mod,lint,sim,rc,err=self.dispatch([])
        self.assertEqual((rc,err),(0,""))
        self.assertEqual(lint.call_args_list,[mock.call(key,"mock-verilator",config_dir=mod.BUILD_CFG_HW)
                                              for key in LINT_TARGETS])
        self.check_sim(mod,sim,mod.DEFAULT_BUILD_DIR)

    def test_ordinary_is_not_a_named_default_target(self):
        _,lint,sim,rc,err=self.dispatch(["--sim-only","--test","fabric_ordinary"])
        self.assertEqual(rc,2)
        self.assertIn("unknown sim target: fabric_ordinary",err)
        lint.assert_not_called()
        sim.assert_not_called()

    def test_ordinary_test_imports_need_only_their_own_selective_files(self):
        runner=self.root/"runner"
        verifier=self.root/"verifier"
        runner.mkdir()
        verifier.mkdir()
        for f in ("run_fabric_ordinary.py","fabric_ordinary_inputs.json","test_run_fabric_ordinary.py"):
            shutil.copyfile(SIM/f,runner/f)
        for f in ("verify.py","policy-v2.json","test_verify.py"):
            shutil.copyfile(SIM/"ordinary_result"/f,verifier/f)
        with imports_except("run_dv","verify","ordinary_result"):
            rt=load(runner/"test_run_fabric_ordinary.py","_ordinary_runner_tests")
            self.assertEqual(rt.r.read_manifest()["top"],"VX_p2_coherent_soc_top")
            self.assertGreater(unittest.defaultTestLoader.loadTestsFromModule(rt).countTestCases(),0)
        with imports_except("run_dv","run_fabric_ordinary","test_run_fabric_ordinary"):
            oracle=load(verifier/"verify.py","_selective_verify")
            with mock.patch.dict(sys.modules,{"verify":oracle}):
                vt=load(verifier/"test_verify.py","_ordinary_verifier_tests")
            self.assertIs(vt.verify,oracle)
            self.assertGreater(unittest.defaultTestLoader.loadTestsFromModule(vt).countTestCases(),0)


if __name__=="__main__":
    unittest.main()
