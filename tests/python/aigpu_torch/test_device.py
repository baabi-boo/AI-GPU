# SPDX-License-Identifier: Apache-2.0
import json
import os
from pathlib import Path
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import torch
import aigpu_torch
from device_case import DeviceCase


class Registration(DeviceCase):
    def test_identity_and_conflicts(self):
        self.assertTrue(aigpu_torch.is_registered())
        self.assertTrue(self.api.is_initialized())
        self.assertTrue(self.api.is_available())
        self.assertIs(self.config, aigpu_torch.configuration())
        self.assertIs(self.config, aigpu_torch.register(self.config.library, devices=2,
                                                       memory_bytes=1 << 25))
        self.assertEqual(self.config.library, Path(os.environ["AIGPU_TORCH_PLUGIN"]).resolve())
        self.assertEqual(self.api.device_count(), 2)
        self.assertEqual(self.config.properties()["execution"], "synchronous_host")
        self.assertEqual(self.config.torch_version, torch.__version__)
        self.assertEqual(self.config.pid, os.getpid())
        with self.assertRaisesRegex(RuntimeError, "different options"):
            aigpu_torch.register()
        with self.assertRaisesRegex(RuntimeError, "already configured"):
            torch.ops.aigpu_runtime.configure(1, 100)

    def test_invalid_arguments(self):
        for value in (0, -1, 3.5, 9, True, "2", 1 << 64):
            with self.assertRaises(ValueError):
                aigpu_torch.register(devices=value)
        for value in (0, -1, 2., False, (1 << 63)):
            with self.assertRaises(ValueError):
                aigpu_torch.register(memory_bytes=value)
            with self.assertRaises(ValueError):
                self.api.set_memory_limit(value)
        for value in ("", Path.cwd(), Path("unlikely-to-exist/file.so"), 7):
            with self.assertRaises(ValueError):
                aigpu_torch.register(value)
        with patch.dict(os.environ, {"AIGPU_TORCH_PLUGIN": ""}), self.assertRaises(ValueError):
            aigpu_torch.register()

    def test_pid_mismatch(self):
        with patch("aigpu_torch.registration.os.getpid", return_value=self.config.pid + 1):
            self.assertFalse(aigpu_torch.is_registered())
            self.assertTrue(self.api._is_in_bad_fork())
            self.assertFalse(self.api.is_initialized())
            self.assertEqual(self.api.device_count(), 0)
            with self.assertRaisesRegex(RuntimeError, "fork"):
                self.api.current_device()
            with self.assertRaisesRegex(RuntimeError, "fork"):
                aigpu_torch.register()
        self.assertTrue(self.api.is_initialized())

    def test_device_properties(self):
        for ix in range(2):
            properties = self.api.get_device_properties(ix)
            self.assertEqual(properties.index, ix)
            self.assertEqual(properties.total_memory, self.config.memory_bytes)
            self.assertEqual(self.api.get_device_name(ix), properties.name)
            self.assertFalse(properties.active_hardware)
            self.assertTrue(properties.streams_synchronous)
            self.assertEqual(json.loads(json.dumps(properties.as_record()))["index"], ix)
        for value in (True, "cpu", "aigpu:-1", "aigpu:00", "aigpu:20", "aigpu:2",
                      "aigpu:8", -1, 2, 1.0, torch.device("cpu")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.api.set_device(value)
        with self.assertRaises(RuntimeError):
            torch.ops.aigpu_runtime.memory_stats(256)
        self.assertEqual(self.api.current_device(), 0)

    def test_device_context(self):
        self.assertEqual(self.api._maybe_exchange_device(-1), 0)
        with self.assertRaises(LookupError), self.api.device(torch.device("aigpu:1")):
            self.assertEqual(self.api.current_device(), 1)
            with self.api.device(0):
                self.assertEqual(self.api.current_device(), 0)
                self.api.set_device("aigpu:1")
            self.assertEqual(self.api.current_device(), 1)
            self.assertEqual(torch.empty(0, device="aigpu").device, torch.device("aigpu:1"))
            torch.empty(1, device="aigpu:0")
            self.assertEqual(self.api.current_device(), 1)
            raise LookupError
        self.assertEqual(self.api.current_device(), 0)

    def test_threads(self):
        count = 8
        barrier = Barrier(count)
        def job(worker):
            ordinal = worker & 1
            self.assertEqual(self.api.current_device(), 0)
            with self.api.device(ordinal):
                x = torch.full((5,), worker, device="aigpu")
                stream = self.api.Stream()
                with self.api.stream(stream):
                    barrier.wait(30)
                    self.assertEqual(self.api.current_device(), ordinal)
                    self.assertEqual(self.api.current_stream(), stream)
                    self.same_data(x, torch.full((5,), worker))
                    barrier.wait(30)
                self.assertEqual(self.api.current_stream(), self.api.default_stream())
                return ordinal, stream.stream_id
        with ThreadPoolExecutor(max_workers=count) as workers:
            results = list(workers.map(job, range(count)))
        self.assertEqual(len(set(results)), count)
        for ix in range(2):
            self.assertEqual(self.api.counters(ix)["copy.download_bytes"], 40 * (count // 2))

    def test_stream_and_event(self):
        s, t = self.api.Stream(1), self.api.Stream(1)
        with self.api.stream(None):
            self.assertEqual(self.api.current_device(), 0)
        with self.api.stream(s):
            self.assertEqual(self.api.current_device(), 1)
            self.assertTrue(s.query())
            start = self.api.Event(enable_timing=True)
            stop = self.api.Event(enable_timing=True)
            start.record(s)
            s.synchronize()
            with self.api.stream(t):
                self.assertEqual(self.api.current_stream(), t)
                t.wait_event(start)
                stop.record(t)
            self.assertEqual(self.api.current_stream(), s)
            stop.synchronize()
            self.assertTrue(stop.query())
            self.assertGreaterEqual(start.elapsed_time(stop), 0.)
            self.api.synchronize()
            self.assertEqual(self.api.counters()["host.synchronize"], 2)
            self.api.set_stream(t)
            self.assertEqual(self.api.current_stream(), t)
        self.assertEqual(self.api.current_device(), 0)
        self.assertEqual(self.api.current_stream(1), self.api.default_stream(1))
        self.api.reset_counters(1)
        self.assertEqual(self.api.counters(1), {})

    def test_reject_invalid_stream(self):
        with self.assertRaises(RuntimeError):
            self.api.Stream(priority=-1)
        with self.assertRaises(ValueError):
            self.api.set_stream(torch.Stream(device="cpu"))
        with self.assertRaises(ValueError), self.api.stream(object()):
            pass
        with self.assertRaises(RuntimeError):
            torch.ops.aigpu_runtime.exchange_stream(1, -1)
        with self.assertRaises(RuntimeError):
            torch.ops.aigpu_runtime.exchange_stream(0, 2**60)
        self.assertEqual(self.api.current_stream(), self.api.default_stream())
