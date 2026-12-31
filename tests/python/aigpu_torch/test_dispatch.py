# SPDX-License-Identifier: Apache-2.0
"""Eager ATen integration, context isolation and numerical regression tests."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
from unittest.mock import patch

import torch
import torch.nn.functional as F

from aigpu_torch.dispatch import Log, active_session, bind, install, installed, operators, suspend
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from conv_roundtrip import sample
from dispatch_roundtrip import exercise
from kernel_case import KernelCase, LIBRARY


class Lifecycle(KernelCase):
    def test_process_install(self):
        code = """
import os
import torch
import aigpu_torch
from aigpu_torch.dispatch import install, installed, operators

assert not installed() and len(operators()) == 29
try:
    install()
    raise AssertionError("installed before registration")
except RuntimeError as exc:
    assert "register" in str(exc)
aigpu_torch.register()
name = "aten::convolution"
for key in ("AutogradPrivateUse1", "PrivateUse1"):
    assert not torch._C._dispatch_has_kernel_for_dispatch_key(name, key)
other = torch.library.Library("aten", "IMPL", "PrivateUse1")
other.impl("col2im", lambda *args: args[0])
try:
    install()
    raise AssertionError("replaced existing kernel")
except RuntimeError as exc:
    assert "col2im" in str(exc)
assert not installed()
assert not torch._C._dispatch_has_kernel_for_dispatch_key(name, "PrivateUse1")
other._destroy()
assert install() == install() == operators()
assert installed()
"""
        subprocess.run([sys.executable, "-B", "-W", "error", "-c", code], check=True, timeout=180)

    def test_ordinal_binding(self):
        with self.assertRaisesRegex(RuntimeError, "no native session"):
            active_session(1)
        x = sample(1, 2, 4, 6).to(self.device)
        with bind(self.session, self.device):
            self.assertTrue(installed())
            self.assertIs(active_session(1), self.session)
            self.assertEqual(torch.aigpu.current_device(), 0)
            with self.assertRaisesRegex(RuntimeError, "aigpu:0"):
                F.avg_pool2d(x.to("aigpu:0"), 2)
            with suspend(self.device):
                with self.assertRaisesRegex(RuntimeError, "aigpu:1"):
                    F.avg_pool2d(x, 2)
            with Session(LIBRARY) as inner:
                with bind(inner):
                    self.assertIs(active_session(), inner)
                    self.assertIs(active_session(1), self.session)
                    with self.assertRaisesRegex(RuntimeError, "marker"):
                        with bind(inner, self.device):
                            self.assertIs(active_session(1), inner)
                            raise RuntimeError("marker")
                    self.assertIs(active_session(1), self.session)
            F.avg_pool2d(x, 2)
        with self.assertRaisesRegex(RuntimeError, "no native session"):
            F.avg_pool2d(x, 2)
        self.assertEqual(self.session.stats()["completed"], 1)

    def test_rejected_bindings(self):
        for device in (True, "cpu", torch.device("cpu"), "aigpu:2", -1):
            with self.assertRaises(ValueError), bind(self.session, device):
                self.fail()
        with self.assertRaises(TypeError), bind(object()):
            self.fail()
        with self.assertRaises(TypeError), bind(self.session, log=[]):
            self.fail()
        self.session.close()
        with self.assertRaisesRegex(RuntimeError, "closed"), bind(self.session):
            self.fail()

    def test_shared_session_threads(self):
        log = Log(7)

        def invoke(seed):
            with self.assertRaisesRegex(RuntimeError, "no native session"):
                active_session(1)
            with bind(self.session, self.device, log=log):
                x = torch.full((2, 1, 2, 2), float(seed), device=self.device)
                return F.max_pool2d(x, 2).sum().item()

        with bind(self.session, self.device), ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(list(pool.map(invoke, range(12))), [2. * i for i in range(12)])
        self.assertEqual(log.stats()["dropped"], 5)
        self.assertEqual([x.number for x in log.entries()], list(range(6, 13)))

    def test_task_local(self):
        async def pair(a, b):
            async def verify(session):
                with bind(session, self.device):
                    await asyncio.sleep(0)
                    self.assertIs(active_session(1), session)
            await asyncio.gather(verify(a), verify(b))

        with Session(LIBRARY) as other:
            asyncio.run(pair(self.session, other))

    def test_backward_follows_owning_session(self):
        with Session(LIBRARY) as other:
            x = sample(2, 1, 4, 4).to(self.device).detach().requires_grad_()
            with bind(self.session, 1):
                mid = F.avg_pool2d(x, 2)
            with bind(other, 1):
                F.avg_pool2d(mid, 2).sum().backward()
            self.assertEqual(other.stats()["pullbacks"], 1)
            self.assertEqual(self.session.stats()["pullbacks"], 1)
            self.check_close(x.grad, torch.full_like(x, 1. / 16.))

    def test_log_and_inference(self):
        with self.assertRaises(ValueError):
            Log(True)
        summary = Log(0)
        details = Log()
        x = sample(2, 3, 4, 5)
        y = x.to(self.device)
        with bind(self.session, self.device, log=summary):
            F.avg_pool2d(y, 2)
            F.avg_pool2d(x, 2)
        self.assertEqual(summary.entries(), ())
        self.assertEqual(summary.stats()["attempted"], 1)
        with bind(self.session, self.device, log=details), torch.inference_mode():
            z, ix = F.max_pool2d(y, 2, return_indices=True)
            self.assertFalse(z.requires_grad)
            self.assertFalse(ix.requires_grad)
            self.assertTrue(torch.is_inference(z))
            self.assertTrue(torch.is_inference(ix))
            with self.assertRaisesRegex(ValueError, "padding"):
                F.avg_pool2d(y, 2, padding=2)
        self.assertEqual(details.stats()["attempted"], 2)
        self.assertEqual(details.stats()["errors"], {"ValueError": 1})
        self.assertEqual(details.stats()["failed_operations"], {"avg_pool2d": 1})
        success, failed = details.entries()
        self.assertTrue(success.inference)
        self.assertFalse(success.grad_enabled)
        self.assertEqual(success.inputs[0].shape, tuple(x.shape))
        self.assertEqual(success.outputs[1].dtype, "torch.int64")
        self.assertEqual(success.outputs[0].device, self.device)
        self.assertEqual(failed.error, "ValueError")
        self.assertFalse(failed.outputs)
        json.dumps(success.as_record(), allow_nan=False)
        details.clear()
        self.assertEqual(details.entries(), ())
        self.assertEqual(details.stats()["attempted"], 0)
        with bind(self.session, self.device), torch.no_grad():
            normal = F.avg_pool2d(y, 2)
        self.assertFalse(torch.is_inference(normal))


class Spatial(KernelCase):
    def setUp(self):
        super().setUp()
        self.log = Log()
        self.enterContext(bind(self.session, self.device, log=self.log))

    def both(self, inputs, function, **options):
        calls = self.session.stats()["completed"]
        result = self.compare(inputs, function, function, **options)
        self.assertGreater(self.session.stats()["completed"], calls)
        return result

    def test_catalog(self):
        self.assertTrue(installed())
        self.assertEqual(install(), operators())
        self.assertEqual(len(set(operators())), len(operators()))
        for name in operators():
            for key in ("PrivateUse1", "AutogradPrivateUse1"):
                self.assertTrue(torch._C._dispatch_has_kernel_for_dispatch_key("aten::" + name, key))

    def test_native_graph(self):
        self.assertLess(max(exercise(self.session, self.device)["errors"].values()), 4.e-6)

    def test_convolution(self):
        for rank in (1, 2, 3):
            for transposed in (True, False):
                op = getattr(F, "conv" + ("_transpose" if transposed else "") + str(rank) + "d")
                weight = sample(*((4, 3) if transposed else (6, 2)), *((3,) * rank))
                x = sample(4, *((4,) * rank))
                options = dict(groups=2, stride=2, padding=1)
                if transposed:
                    options["output_padding"] = 1
                self.both(dict(x=x, w=weight, b=sample(6)),
                          lambda x, w, b: op(x, w, b, **options))

    def test_same_and_dilated(self):
        image = sample(1, 2, 5, 6).contiguous(memory_format=torch.channels_last)
        self.both(dict(x=image, w=sample(2, 1, 3, 3)),
                  lambda x, w: F.conv2d(x, w, padding="same", dilation=2, groups=2))

    def test_activations_do_not_change_dispatch(self):
        x = sample(1, 3, 5, 6)
        self.both(dict(x=x, w=sample(2, 3, 2, 2)),
                  lambda x, w: F.silu(F.conv2d(x, w)).flatten(1))
        self.assertEqual(self.log.stats()["operations"], {"convolution": 1})

    def test_pooling(self):
        for rank in (1, 2, 3):
            x = sample(2, 3, *([5] * rank))
            average = getattr(F, f"avg_pool{rank}d")
            maximum = getattr(F, f"max_pool{rank}d")
            pool = getattr(F, f"adaptive_avg_pool{rank}d")
            adaptive_max = getattr(F, f"adaptive_max_pool{rank}d")
            self.both(dict(x=x), lambda x: average(x, 3, 2, 1, True, False))
            self.both(dict(x=x), lambda x: maximum(x, 2, stride=2, dilation=2))
            self.both(dict(x=x), lambda x: pool(x, 3))
            self.both(dict(x=x), lambda x: adaptive_max(x, 2))
        self.both(dict(x=sample(2, 4, 4)), lambda x: F.avg_pool2d(x, 2, divisor_override=5))

    def test_max_unpool(self):
        for rank in (1, 2, 3):
            x = sample(2, 3, *([4] * rank))
            pool = getattr(F, f"max_pool{rank}d")
            unpool = getattr(F, f"max_unpool{rank}d")

            def reconstruct(x):
                result, indices = pool(x, 2, return_indices=True)
                self.assertEqual(indices.dtype, torch.int64)
                return unpool(result, indices, 2)

            self.both(dict(x=x), reconstruct)

    def test_pool_indices_ties(self):
        x = torch.ones(2, 3, 6, 5, requires_grad=True)
        for op in (F.max_pool2d, F.adaptive_max_pool2d):
            values, ix = op(x, 2, return_indices=True)
            actual, indices = op(x.to(self.device), 2, return_indices=True)
            self.check_close(values, actual)
            self.check_close(ix, indices)
            actual.sum().backward()
            self.check_close(x.grad.sum(), torch.tensor(float(values.numel())))
            x.grad = None

    def test_collision_and_negative_indices(self):
        x = torch.ones(1, 2, 3, 4, device=self.device)
        indices = torch.zeros_like(x, dtype=torch.int64)
        with self.assertRaises(KernelError):
            F.max_unpool2d(x, indices, 2)
        indices.fill_(-1)
        with self.assertRaisesRegex(ValueError, "negative"):
            F.max_unpool2d(x, indices, 2)

    def test_fold(self):
        for shape in ((2, 5, 6), (1, 3, 5, 6)):
            self.both(dict(x=sample(*shape)), lambda x: F.fold(
                F.unfold(x, (2, 3), padding=1, stride=(1, 2), dilation=(2, 1)),
                (5, 6), (2, 3), padding=1, stride=(1, 2), dilation=(2, 1)))

    def test_resize(self):
        for rank in (1, 2, 3):
            x = sample(1, 2, *([4] * rank))
            for mode in ("nearest", "nearest-exact", ("linear", "bilinear", "trilinear")[rank - 1]):
                self.both(dict(x=x), lambda x: F.interpolate(x, scale_factor=1.5, mode=mode))
                self.both(dict(x=x), lambda x: F.interpolate(x, size=3, mode=mode))
        x = sample(2, 2, 7, 6)
        for mode in ("bilinear", "bicubic"):
            for aa in (True, False):
                self.both(dict(x=x), lambda x: F.interpolate(x, size=(4, 3), mode=mode,
                                                             align_corners=False, antialias=aa))
        with self.assertRaisesRegex(ValueError, "recompute_scale_factor"):
            F.interpolate(x.to(self.device), scale_factor=1.5)
        self.both(dict(x=x), lambda x: F.interpolate(x, scale_factor=1.5, recompute_scale_factor=True))
        self.both(dict(x=x), lambda x: F.interpolate(x, scale_factor=1.5,
                                                      mode="bilinear", align_corners=True))

    def test_grid_warp(self):
        for rank in (2, 3):
            x = sample(2, 1, *([5] * rank))
            theta = sample(2, rank, rank + 1)
            for mode in (("nearest", "bilinear", "bicubic") if rank == 2 else ("nearest", "bilinear")):
                def warp(x, theta):
                    grid = F.affine_grid(theta, (2, 1, *([3] * rank)), align_corners=False)
                    return F.grid_sample(x, grid, mode=mode, padding_mode="reflection", align_corners=False)
                self.both(dict(x=x, theta=theta), warp, atol=6.e-5, rtol=6.e-5)

    def test_discrete_scale_boundaries(self):
        for rank in (1, 2, 3):
            x = torch.arange(62.).reshape(*([1] * (rank + 1)), 62).requires_grad_()
            for mode, m, i in (("nearest", 14, 7), ("nearest-exact", 7, 3)):
                target = (1,) * (rank - 1) + (m,)
                y = self.both(dict(x=x), lambda x: F.interpolate(x, size=target, mode=mode),
                              atol=0., rtol=0.)
                self.assertEqual(y.flatten()[i].item(), 30.)
                self.assertEqual(self.session.calls()[-1].name, "aigpu_grid")

    def test_admission_before_coordinate_materialization(self):
        x = torch.ones(1, 1, 2, 2, device=self.device)
        field = x[0, 0, 0, 0].expand(1, 8192, 8192, 2)
        tiny = Budget(staging_bytes=64)
        with Session(LIBRARY, budget=tiny) as limited, bind(limited, self.device):
            with patch("aigpu_torch.dispatch.interpolation.nearest_pixels") as convert:
                with self.assertRaises(ResourceError):
                    F.grid_sample(x, field, mode="nearest", align_corners=False)
                convert.assert_not_called()
            with self.assertRaises(ResourceError):
                F.max_unpool2d(x, torch.zeros_like(x, dtype=torch.int64), 2)
            self.assertEqual(limited.stats()["attempted"], 0)

    def test_nearest_grid_halfway_rounding(self):
        for rank in (2, 3):
            x = torch.arange(2.).reshape(*([1] * (rank + 1)), 2).requires_grad_()
            grid = torch.zeros(*([1] * (rank + 1)), rank)
            grid[..., 0] = 2. ** -30
            grid.requires_grad_()
            for padding in ("zeros", "border", "reflection"):
                y = self.both(dict(x=x, g=grid), lambda x, g: F.grid_sample(
                    x, g, mode="nearest", padding_mode=padding, align_corners=False),
                    atol=0., rtol=0.)
                self.assertEqual(y.item(), 0.)

    def test_dtype_and_device(self):
        x = sample(2, 1, 5, 6).to(self.device)
        for dtype in (torch.bfloat16, torch.float16):
            result = F.avg_pool2d(x.to(dtype), 2)
            self.assertEqual(result.dtype, dtype)
            self.check_close(result.float(), F.avg_pool2d(x.detach().cpu().to(dtype), 2).float(),
                             atol=.01, rtol=.01)
        w = torch.ones(2, 1, 3, 3)
        with self.assertRaises((ValueError, RuntimeError)):
            F.conv2d(x, w.to("aigpu:0"))
        with self.assertRaises((ValueError, RuntimeError)):
            F.conv2d(x, w.to(device=self.device, dtype=torch.float16))

    def test_errors(self):
        x = sample(2, 3, 4, 4).to(self.device)
        grid = sample(1, 2, 2, 2).to(self.device)
        with self.assertRaisesRegex(ValueError, "batch"):
            torch.ops.aten.grid_sampler_2d(x, grid, 1, 1, False)
        with self.assertRaisesRegex(ValueError, "rank"):
            torch.ops.aten.avg_pool3d(x[0], (1, 2, 3))
        with self.assertRaisesRegex(ValueError, "dilation"):
            F.max_pool2d(x, 2, dilation=6, padding=1)
        with self.assertRaisesRegex(ValueError, "affine"):
            torch.ops.aten.affine_grid_generator(x, [2, 3, 4, 4], False)


class Normalization(KernelCase):
    def test_native_statistics(self):
        for dtype in (torch.float16, torch.bfloat16, torch.float32):
            for parameters in (dtype, torch.float32):
                for training in (True, False):
                    with self.subTest(dtype=dtype, affine=parameters, train=training):
                        x = torch.randn(3, 4, 5, dtype=dtype)
                        w = torch.randn(4, dtype=parameters)
                        b = torch.randn_like(w)
                        mean, var = torch.zeros_like(w), torch.ones_like(w)
                        values = [x, w, b, mean, var]
                        sources = [v.to(self.device) for v in values]
                        op = torch.ops.aten.native_batch_norm.default
                        expected = op(*values, training, .3, 1.e-5)
                        with bind(self.session, self.device):
                            actual = op(*sources, training, .3, 1.e-5)
                        tolerance = .025 if torch.bfloat16 == dtype else .003 if dtype == torch.float16 else 3.e-5
                        for left, right in zip((*actual, *sources[3:]), (*expected, mean, var), strict=True):
                            self.check_close(left, right, atol=tolerance, rtol=tolerance)
                        for tensor in actual[1:]:
                            self.assertEqual(tensor.numel(), 4 if training else 0)
                            self.assertFalse(tensor.requires_grad)

    def test_instance_and_batch(self):
        for module in (torch.nn.BatchNorm1d(3, momentum=None), torch.nn.BatchNorm2d(3, affine=False),
                       torch.nn.InstanceNorm2d(3, track_running_stats=True, affine=True),
                       torch.nn.InstanceNorm3d(3)):
            from copy import deepcopy
            model = deepcopy(module).to(self.device)
            shape = (3, 3, *([3] * int(type(module).__name__[-2])))
            log = Log()
            for train in (True, True, False):
                x = torch.randn(shape, requires_grad=True)
                y = x.detach().to(self.device).requires_grad_()
                expected = module.train(train)(x)
                with bind(self.session, self.device, log=log):
                    actual = model.train(train)(y)
                self.check_close(actual, expected)
                seed = torch.randn_like(expected)
                expected.backward(seed)
                actual.backward(seed.to(self.device))
                self.check_close(y.grad, x.grad)
                for name, param in model.named_parameters():
                    self.check_close(param.grad, module.get_parameter(name).grad)
                for name, buffer in model.named_buffers():
                    self.check_close(buffer, module.get_buffer(name))
            self.assertEqual(log.stats()["operations"], {"native_batch_norm": 3})

    def test_rejected_state(self):
        x = torch.randn(3, 4, 2).to(self.device)
        p = torch.zeros(4, device=self.device)
        q = torch.ones(4, device=self.device)
        op = torch.ops.aten.native_batch_norm.default
        with bind(self.session, self.device):
            for args in ((p, None, p, q, True), (None, p, p, q, True), (None, None, p, p, False),
                         (None, None, None, q, True), (None, None, None, None, False),
                         (p.half(), None, p, q, False), (None, None, x[0, :, 0], q, True),
                         (None, None, p, q.clone().requires_grad_(), False)):
                with self.assertRaises(ValueError):
                    op(x, *args, .1, 1.e-5)
        self.assertFalse(self.session.calls())
        self.assertTrue(torch.equal(p.cpu(), torch.zeros(4)))
        self.assertTrue(torch.equal(q.cpu(), torch.ones(4)))

    def test_failed_admission(self):
        module = torch.nn.BatchNorm2d(3).to(self.device)
        data = torch.randn(2, 3, 5, 3).to(self.device)
        log = Log()
        with Session(LIBRARY, budget=Budget(staging_bytes=1)) as other:
            with bind(other, self.device, log=log), self.assertRaises(ResourceError):
                module(data)
            self.assertFalse(other.calls())
        self.assertEqual(log.stats()["failed_operations"], {"native_batch_norm": 1})
        # The public PyTorch module updates its own counter before dispatch.
        self.assertEqual(module.num_batches_tracked.item(), 1)
        self.assertTrue(torch.equal(module.running_mean.cpu(), torch.zeros(3)))
        self.assertTrue(torch.equal(module.running_var.cpu(), torch.ones(3)))
