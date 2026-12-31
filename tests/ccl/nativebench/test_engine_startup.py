# SPDX-License-Identifier: Apache-2.0
"""Check external deployment selection, durable failure and unscored recovery."""

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from aigpu_ccl import checkpoint, owner, rankbench as b, rankcheck
from aigpu_ccl.rankbench import delivery, exchange
from bench_case import CORPUS, STUDY, Directory


class Admission(Directory):
    def setUp(self):
        super().setUp()
        self.study = replace(STUDY, phases=(b.Phase(1, 1, scoring=b.Scoring("host")),))

    def test_unavailable_host(self):
        for value in ("", "./relative.so", str(self.base)):
            with self.subTest(name=value), patch.dict(os.environ, AIGPU_OWNER_LIBRARY=value):
                with self.assertRaises(ValueError):
                    b.run(self.study, CORPUS, self.path)
                self.assertFalse(self.path.exists())
        with patch.dict(os.environ, AIGPU_OWNER_LIBRARY=str(self.base / "missing")):
            with self.assertRaises(FileNotFoundError):
                rankcheck.run(self.study, CORPUS, self.path)
        self.assertFalse(self.path.exists())

    def test_unavailable_later_phase(self):
        policy = b.Scoring("simx")
        study = replace(self.study, phases=(b.Phase(1, 1), b.Phase(2, 0, scoring=policy)))
        for driver in ("", "host", "auto"):
            with self.subTest(driver=driver), patch.dict(os.environ, VORTEX_DRIVER=driver):
                with self.assertRaisesRegex(ValueError, "VORTEX_DRIVER"):
                    b.run(study, CORPUS, self.path)
                self.assertFalse(self.path.exists())
        env = {
            "VORTEX_DRIVER": "simx", "AIGPU_OWNER_SIMX": os.environ["AIGPU_OWNER_LIBRARY"],
            "AIGPU_OWNER_IMAGE": "",
        }
        with patch.dict(os.environ, env), self.assertRaisesRegex(ValueError, "AIGPU_OWNER_IMAGE"):
            b.run(study, CORPUS, self.path)
        self.assertFalse(self.path.exists())

    def test_host_only_library(self):
        env = {
            "VORTEX_DRIVER": "simx", "AIGPU_OWNER_SIMX": os.environ["AIGPU_OWNER_LIBRARY"],
            "AIGPU_OWNER_IMAGE": str(Path(__file__).absolute()),
        }
        # This test requires the portable release selected as the
        # host library. The dual DSO also provides a host backend.
        from aigpu_ccl.owner import _native

        if _native.library(env["AIGPU_OWNER_SIMX"]).Backends() & _native.SIMX:
            self.skipTest("select the portable host library")
        study = replace(self.study, phases=(b.Phase(1, 1, scoring=b.Scoring("simx")),))
        with patch.dict(os.environ, env), self.assertRaisesRegex(ValueError, "does not provide"):
            b.run(study, CORPUS, self.path)
        self.assertFalse(self.path.exists())

    def test_ticket(self):
        vault = checkpoint.Vault.create(self.path)
        trainer = self.study.trainer(CORPUS)
        observed = delivery.preflight(self.study)["host"]
        ticket = exchange.Ticket(0, 17, 0, 0, 0, str(self.path), vault.identity.hex(),
                                 trainer.identity.hex(), CORPUS.fingerprint.hex(),
                                 CORPUS.count, CORPUS.events, None, observed)
        exchange.stage(self.base, self.study, CORPUS)
        folder = exchange.launch(self.base, ticket)
        loaded, study, _ = exchange.join(folder)
        self.assertEqual(loaded, ticket)
        commands = delivery.workers(folder, loaded, 3)
        locations = [Path(entry.directory) for entry in commands]
        self.assertEqual(len(set(locations)), 3)
        self.assertTrue(all(path.is_dir() and path.parent == folder for path in locations))
        with delivery.resources(study, loaded) as ready:
            self.assertEqual(ready.scorer.engine.backend, "host")
            self.assertFalse(ready.scorer.engine.closed)
        self.assertTrue(ready.scorer.engine.closed)
        damaged = replace(observed, library_bytes=observed.library_bytes + 1)
        for observation in (None, damaged):
            with self.assertRaisesRegex(ValueError, "deployment changed"):
                with delivery.resources(study, replace(loaded, installation=observation)):
                    self.fail("inconsistent deployment reached execution")
        with self.assertRaisesRegex(ValueError, "unexpected owner"):
            with delivery.resources(STUDY, loaded):
                self.fail("unscored ticket accepted a deployment")

    def test_dynamic_admission_and_recovery(self):
        # For training, at least one exclusion per query is certain.
        # This corpus has strictly more. Select that lower-bound byte
        # budget, using one validation query to avoid an earlier veto.
        initial = replace(self.study, capacity=1)
        stage, = b.plan(initial, CORPUS).phases
        bound = stage.scoring.training[0].host_peak.low
        self.assertLess(stage.scoring.validation[0].host_peak.high, bound)
        policy = b.Scoring("host", limits=owner.Limits(host_bytes=bound, device_bytes=0))
        tight = replace(initial, phases=(b.Phase(1, 1, scoring=policy),))
        b.plan(tight, CORPUS)
        self.prepare(tight)
        rejected = subprocess.run(
            [sys.executable, "-B", "-W", "error", "-m", "aigpu_ccl.rankbench",
             "run", self.config, self.data, self.path],
            text=True, capture_output=True, check=False, timeout=300)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("owner host array budget exceeded", rejected.stderr)
        self.assertIn("phase 0 failed", rejected.stderr)
        self.assertEqual(rejected.stdout, "")
        vault = checkpoint.Vault(self.path)
        self.assertFalse(vault.catalog().latest)
        with patch.dict(os.environ, AIGPU_OWNER_LIBRARY=""):
            portable = replace(initial, phases=(b.Phase(1, 1),))
            result = b.resume(portable, CORPUS, vault, generation=0, updates=0)
        self.assertEqual(result.updates, 1)
        self.assertNotIn("scoring", result.as_dict()["summary"])
        self.assertEqual(vault.audit().catalog.latest, 1)

    @unittest.skipUnless(os.environ.get("AIGPU_TEST_OWNER_SIMX") == "1", "select RV64 owner kernel")
    def test_empty_image(self):
        image = self.base / "empty.vxbin"
        image.touch()
        policy = b.Scoring("simx")
        study = replace(self.study, phases=(b.Phase(1, 1, scoring=policy),))
        with patch.dict(os.environ, AIGPU_OWNER_IMAGE=str(image)):
            with self.assertRaisesRegex(ValueError, "empty SimX"):
                b.run(study, CORPUS, self.path)
        self.assertFalse(self.path.exists())
