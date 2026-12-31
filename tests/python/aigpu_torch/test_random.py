# SPDX-License-Identifier: Apache-2.0
import torch
from device_case import DeviceCase


class Random(DeviceCase):
    def test_seed_equivalence(self):
        for seed in (0, -1, -(1 << 63), 1 << 63, (1 << 64) - 1):
            torch.manual_seed(seed)
            expected = torch.initial_seed()
            self.assertEqual(self.api.initial_seed(), expected)
            with self.api.device(1):
                self.assertEqual(self.api.initial_seed(), expected)
        for seed in (1 << 64, -1 - (1 << 63), True, "42", 0.5):
            with self.assertRaises((TypeError, ValueError)):
                self.api.manual_seed(seed)

    def test_independent_ordinals(self):
        self.api.manual_seed_all(111)
        cpu = torch.get_rng_state()
        a = torch.rand(17, device="aigpu:0")
        self.assertTrue(torch.equal(cpu, torch.get_rng_state()))
        b = torch.rand(17, device="aigpu:1")
        self.same_data(a, b.cpu())
        self.same_data(a, torch.rand(17, generator=torch.Generator().manual_seed(111)))
        self.api.manual_seed(222)
        self.assertEqual(self.api.initial_seed(), 222)
        with self.api.device(1):
            self.assertEqual(self.api.initial_seed(), 111)
        self.api.seed_all()
        value = self.api.initial_seed()
        with self.api.device(1):
            self.assertEqual(self.api.initial_seed(), value)
            self.api.seed()
        self.assertEqual(self.api.initial_seed(), value)

    def test_producers_use_explicit_generator(self):
        before = self.api.get_rng_state(1)
        gpu = torch.Generator(device="aigpu:1").manual_seed(546)
        self.assertEqual(gpu.device, torch.device("aigpu:1"))
        cpu = torch.Generator().manual_seed(546)
        x = torch.empty((7, 13), device=gpu.device).t()
        ref = torch.empty((7, 13)).t()
        for name, args in (("uniform_", (-.1, 1.)), ("exponential_", (.75,)),
                           ("normal_", (1.25, .125)), ("bernoulli_", (.125,)),
                           ("random_", ()), ("random_", (7,)), ("random_", (-22, 11))):
            with self.subTest(name=name, args=args):
                returned = getattr(x, name)(*args, generator=gpu)
                self.assertIs(x, returned)
                getattr(ref, name)(*args, generator=cpu)
                self.same_data(x, ref, index=1)
        self.assertTrue(torch.equal(before, self.api.get_rng_state(1)))
        self.assertTrue(torch.equal(gpu.get_state(), cpu.get_state()))
        copy = gpu.clone_state()
        self.assertEqual(copy.initial_seed(), 546)
        x.normal_(generator=copy)
        ref.normal_(generator=cpu)
        self.same_data(x, ref, index=1)
        self.assertFalse(torch.equal(gpu.get_state(), copy.get_state()))
        gpu.set_state(copy.get_state())
        self.assertTrue(torch.equal(gpu.get_state(), cpu.get_state()))
        with self.assertRaises(RuntimeError):
            gpu.get_offset()
        with self.assertRaises(RuntimeError):
            gpu.set_offset(3)

    def test_probability_tensor(self):
        p = torch.linspace(0., 1., 33)
        self.api.manual_seed(186)
        x = torch.bernoulli(p.to("aigpu"))
        self.same_data(x, torch.bernoulli(p, generator=torch.Generator().manual_seed(186)))
        with self.assertRaises(RuntimeError):
            x.bernoulli_(p.to("aigpu:1"))

    def test_restore_all_or_none(self):
        self.api.manual_seed_all(7)
        previous = self.api.get_rng_state_all()
        a = torch.randn((3, 3), device="aigpu")
        b = torch.randint(-5, 3, (19,), device="aigpu:1")
        after = self.api.get_rng_state_all()
        with self.assertRaises(RuntimeError):
            self.api.set_rng_state_all([previous[0], previous[1][:-15]])
        for data, state in zip(after, self.api.get_rng_state_all()):
            self.assertTrue(torch.equal(data, state))
        with self.assertRaises(ValueError):
            self.api.set_rng_state_all([])
        with self.assertRaises(TypeError):
            self.api.set_rng_state(a)
        with self.assertRaises(RuntimeError):
            self.api.set_rng_state(torch.zeros(20, dtype=torch.float32))
        self.api.set_rng_state_all(previous)
        self.same_data(torch.randn((3, 3), device="aigpu"), a.cpu())
        self.same_data(torch.randint(-5, 3, (19,), device="aigpu:1"), b.cpu(), index=1)

    def test_fork_rng(self):
        self.api.manual_seed(55)
        with torch.random.fork_rng(devices=[0], device_type="aigpu"):
            a = torch.rand(15, device="aigpu")
        self.same_data(a, torch.rand(15, device="aigpu").cpu())
        self.assertEqual(self.api.counters()["rng.uniform"], 2)

    def test_mismatched_generator(self):
        out = torch.empty(12, device="aigpu:1")
        for kind in ("cpu", "aigpu:0"):
            with self.assertRaises(RuntimeError):
                out.normal_(generator=torch.Generator(device=kind))
