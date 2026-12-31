# SPDX-License-Identifier: Apache-2.0
from copy import deepcopy
import io
import pickle
from unittest import mock

import torch

from kernel_case import KernelCase, LIBRARY
from optimizer_roundtrip import exercise
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.optim import Clipping, DynamicScale, Optimizer, Scale


class Algorithms(KernelCase):
    def test_mixed_groups_clipping_and_overflow(self):
        result = exercise(self.session)
        self.assertEqual(result["run"]["completed"], 4)
        self.assertLess(max(result["errors"]), 2e-6)

    def test_independent_torch_optimizers(self):
        for name, implementation, options in (
            ("adam", torch.optim.Adam, dict(betas=(.85, .92), amsgrad=True)),
            ("adamw", torch.optim.AdamW, dict(betas=(.95, .998), maximize=True)),
            ("sgd", torch.optim.SGD, dict(momentum=.9, dampening=.4)),
            ("sgd", torch.optim.SGD, dict(maximize=True)),
            ("rmsprop", torch.optim.RMSprop, dict(alpha=.95)),
            ("rmsprop", torch.optim.RMSprop, dict(centered=True, momentum=.2)),
            ("adagrad", torch.optim.Adagrad, dict(lr_decay=.005)),
        ):
            with self.subTest(name=name, options=options):
                config = dict(lr=.016, weight_decay=.1, **options)
                trial = torch.randn(6, 4).t().to(self.device).requires_grad_()
                expected = trial.detach().cpu().requires_grad_()
                reference = implementation([expected], **config)
                current = Optimizer(self.session, [trial], algorithm=name, **config)
                for _ in range(7):
                    grad = torch.randn_like(expected)
                    trial.grad = grad.to(self.device)
                    expected.grad = grad
                    reference.step()
                    current.step()
                    self.check_close(trial, expected, atol=3e-6, rtol=2e-5)
                    self.check_close(trial.grad, grad, atol=0, rtol=0)
                    self.assertEqual(current.last_report.active, 24)

    def test_lion_numerical_update(self):
        p = torch.randn(4, device=self.device, requires_grad=True)
        x = p.detach().cpu()
        moving = torch.zeros_like(x)
        opt = Optimizer(self.session, [p], algorithm="lion", lr=.02, weight_decay=.08)
        for _ in range(15):
            grad = torch.randn_like(x)
            p.grad = grad.to(self.device)
            direction = (.9 * moving + .1 * grad).sign()
            moving = .99 * moving + .01 * grad
            x = (1 - .02 * .08) * x - .02 * direction
            opt.step()
            self.check_close(p, x, atol=1e-6)
            self.check_close(opt.state[p]["first"], moving, atol=1e-6)

    def test_hold_and_missing_gradient(self):
        p, q = (torch.ones(4, requires_grad=True) for _ in range(2))
        opt = Optimizer(self.session, [{"params": [p]}, {"params": [q], "algorithm": "hold"}],
                        algorithm="adamw", weight_decay=.5, lr=.01)
        self.assertIsNone(opt.estimate())
        q.grad = torch.full_like(q, float("inf"))
        self.assertIsNone(opt.step())
        self.assertIsNone(opt.last_report)
        self.assertFalse(opt.state)
        p.grad = torch.tensor([1., 2., 3., 4.])
        opt.step()
        self.assertEqual(opt.state[p]["step"], 1)
        self.assertNotIn(q, opt.state)
        first = p.detach().clone()
        opt.param_groups[0]["algorithm"] = "hold"
        opt.load_state_dict(opt.state_dict())
        opt.step()
        self.assertIsNone(opt.last_report)
        self.check_close(p, first)
        opt.param_groups[0]["algorithm"] = "adamw"
        opt.step()
        self.assertEqual(opt.state[p]["step"], 2)
        self.check_close(q, torch.ones(4))

    def test_unscale_clamp_and_global_norm(self):
        for norm, value in (("l1", 4.), ("l2", 6.**.5), ("inf", 2.)):
            data = torch.zeros(4, device=self.device, requires_grad=True)
            opt = Optimizer(self.session, [data], algorithm="sgd", lr=1.,
                            clipping=Clipping(1., norm=norm, epsilon=0., max_value=2))
            data.grad = torch.tensor([4., -12., 0., -4.], device=self.device)
            opt.step(loss_scale=4)
            self.assertEqual(opt.last_report.clamped, 1)
            self.assertAlmostEqual(opt.last_report.norm, value)
            self.check_close(data, -torch.tensor([1., -2., 0., -1.]) / value)

    def test_closure_schedule_and_scalar(self):
        p = torch.tensor(2., device=self.device, requires_grad=True)
        opt = Optimizer(self.session, [p], algorithm="sgd", lr=.125)
        scheduler = torch.optim.lr_scheduler.StepLR(opt, 1, gamma=.5)

        def closure():
            self.assertTrue(torch.is_grad_enabled())
            opt.zero_grad()
            loss = p.square()
            loss.backward()
            return loss

        self.assertEqual(opt.step(closure).item(), 4.)
        self.assertEqual(p.item(), 1.5)
        scheduler.step()
        self.assertEqual(opt.step(closure).item(), 2.25)
        self.assertEqual(p.item(), 1.3125)
        with self.assertRaisesRegex(RuntimeError, "already in progress"):
            opt.step(lambda: opt.step())


class Precision(KernelCase):
    def test_accumulation_against_master(self):
        for dtype in torch.float16, torch.bfloat16:
            x = torch.ones(5, device=self.device, dtype=dtype, requires_grad=True)
            opt = Optimizer(self.session, [x], algorithm="sgd", lr=.0001,
                            dynamic_scale=DynamicScale(initial=8., interval=2, maximum=16.))
            expected = torch.ones(5)
            for _ in range(28):
                opt.zero_grad(set_to_none=True)
                opt.scale(x.mean() * 5).backward()
                expected.sub_(.0001)
                opt.step()
            self.check_close(opt.state[x]["master"], expected, atol=1e-6)
            self.check_close(x, expected.to(dtype), atol=0., rtol=0.)
            self.assertEqual(opt.get_scale(), 16.)
            self.assertLess(x.flatten()[0].item(), 1.)

    def test_overflow_skip_and_saturation(self):
        p = torch.ones(5, requires_grad=True)
        opt = Optimizer(self.session, [p], dynamic_scale=DynamicScale(initial=1., minimum=.25,
                                                                       maximum=2., interval=1))
        for scale in (.5, .25, .25):
            p.grad = torch.full_like(p, torch.inf if opt.get_scale() == 1. else torch.finfo(p.dtype).max)
            opt.step()
            self.assertTrue(opt.last_report.skipped)
            self.assertEqual(opt.get_scale(), scale)
            self.assertEqual(opt.last_report.nonfinite, 5)
            self.assertNotIn(p, opt.state)
            self.check_close(p, torch.ones(5))
        for scale in (.5, 1., 2., 2.):
            p.grad.fill_(1.)
            opt.step()
            self.assertEqual(opt.get_scale(), scale)
            self.assertFalse(opt.last_report.skipped)
        self.assertEqual(opt.state[p]["step"], 4)
        self.assertEqual(Scale.from_record(opt.scaling.as_record()), opt.scaling)
        with self.assertRaises(ValueError):
            opt.step(loss_scale=3.)

    def test_checkpoint_roundtrip_and_resume(self):
        x = torch.randn(4, device=self.device, requires_grad=True, dtype=torch.bfloat16)
        opt = Optimizer(self.session, [x], clipping=Clipping(2.),
                        dynamic_scale=DynamicScale(initial=4., interval=3))
        x.grad = torch.randn_like(x)
        opt.step()
        structure = io.BytesIO()
        torch.save(opt.state_dict(), structure)
        structure.seek(0)
        data = torch.load(structure, weights_only=True, map_location="cpu")
        y = x.detach().clone().requires_grad_()
        other = Optimizer(self.session, [y])
        other.load_state_dict(data)
        for _ in range(3):
            x.grad = torch.randn_like(x)
            y.grad = x.grad.clone()
            opt.step()
            other.step()
            self.check_close(x, y, atol=0, rtol=0)
            self.assertEqual(opt.last_report, other.last_report)
            other.load_state_dict(other.state_dict())
            for key in "master", "first", "second":
                actual, expected = other.state[y][key], opt.state[x][key]
                self.assertEqual(actual.dtype, torch.float32)
                self.assertEqual(actual.device.type, "cpu")
                self.check_close(actual, expected, atol=0., rtol=0.)
                self.assertNotEqual(actual.data_ptr(), expected.data_ptr())
        with self.assertRaises(TypeError):
            pickle.dumps(opt)

    def test_master_refresh(self):
        p = torch.ones(4, device=self.device, dtype=torch.float16, requires_grad=True)
        p.grad = torch.ones_like(p)
        opt = Optimizer(self.session, [p])
        opt.step()
        with torch.no_grad():
            p.zero_()
        with self.assertRaisesRegex(RuntimeError, "outside"):
            opt.step()
        self.assertEqual(opt.refresh_masters(), 1)
        self.assertEqual(opt.state[p]["step"], 1)
        opt.step()
        self.assertEqual(opt.state[p]["step"], 2)
        opt.reset_state(group=0)
        self.assertEqual(opt.refresh_masters(), 0)

    def test_incomplete_scale_policy_cannot_change_growth(self):
        value = torch.ones(3, requires_grad=True)
        value.grad = torch.ones_like(value)
        opt = Optimizer(self.session, [value],
                        dynamic_scale=DynamicScale(initial=8., interval=2))
        opt.step()
        self.assertEqual(opt.scaling.tracker, 1)
        for key in opt.scaling.as_record()["policy"]:
            state = deepcopy(opt.state_dict())
            del state["b2"]["scale"]["policy"][key]
            with self.assertRaisesRegex(ValueError, "policy"):
                opt.load_state_dict(state)
        opt.step()
        self.assertEqual(opt.get_scale(), 16.)


class Atomicity(KernelCase):
    def test_nonfinite_and_narrowing(self):
        a = torch.ones(2, requires_grad=True)
        b = torch.ones(3, dtype=torch.float16, requires_grad=True)
        update = Optimizer(self.session, [a, b], algorithm="sgd", lr=65536.)
        a.grad = torch.ones_like(a)
        b.grad = torch.full_like(b, torch.inf)
        with self.assertRaises(KernelError):
            update.step()
        b.grad.fill_(4)
        with self.assertRaises(FloatingPointError):
            update.step()
        self.check_close(a, torch.ones_like(a))
        self.check_close(b, torch.ones_like(b))
        self.assertFalse(update.state)
        self.assertIsNone(update.last_report)

    def test_copy_rollback(self):
        a = torch.randn(4, requires_grad=True)
        b = torch.randn(5, requires_grad=True)
        a.grad = torch.ones_like(a)
        b.grad = torch.ones_like(b)
        opt = Optimizer(self.session, [a, b])
        original = torch.Tensor.copy_
        first = [True]

        def fail_once(dest, src, *args, **kwargs):
            if dest is b and first and first.pop():
                raise RuntimeError("injected copy failure")
            return original(dest, src, *args, **kwargs)

        before = [x.detach().clone() for x in (a, b)]
        with mock.patch.object(torch.Tensor, "copy_", fail_once):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                opt.step()
        self.check_close(a, before[0])
        self.check_close(b, before[1])
        self.assertFalse(opt.state)
        opt.step()
        self.assertEqual(opt.state[a]["step"], 1)

    def test_overlap_and_budget(self):
        storage = torch.ones(8)
        p = storage[:5].requires_grad_()
        q = storage[4:].requires_grad_()
        p.grad = torch.ones_like(p)
        opt = Optimizer(self.session, [p, q])
        with self.assertRaisesRegex(ValueError, "overlap"):
            opt.step()
        q = torch.ones(4, requires_grad=True)
        q.grad = q.detach()
        with self.assertRaisesRegex(ValueError, "overlap"):
            Optimizer(self.session, [q]).step()
        held = torch.ones_like(q, requires_grad=True)
        held.grad = q.detach()
        q.grad = torch.ones_like(q)
        with self.assertRaisesRegex(ValueError, "overlap"):
            Optimizer(self.session, [{"params": [q]}, {"params": [held], "algorithm": "hold"}]).step()
        with Session(LIBRARY, budget=Budget(staging_bytes=32)) as session:
            with self.assertRaises(ResourceError):
                Optimizer(session, [p]).step()
            self.assertEqual(session.stats()["completed"], 0)
        self.check_close(storage, torch.ones(8))

    def test_bad_state_does_not_install(self):
        p = torch.ones(3, requires_grad=True)
        p.grad = torch.ones_like(p)
        opt = Optimizer(self.session, [p], amsgrad=True)
        opt.step()
        saved = deepcopy(opt.state_dict())
        for kind in ("step", "third", "alias", "orphan", "dtype", "counter", "layout"):
            data = deepcopy(saved)
            state = data["state"][0]
            if kind == "step":
                state["step"] = -1
            elif kind == "third":
                state["third"].fill_(-1)
            elif kind == "alias":
                data["param_groups"][0]["params"] = [0, 0]
            elif kind == "orphan":
                data["state"][5] = {}
            elif kind == "dtype":
                state["first"] = state["first"].half()
            elif kind == "counter":
                data["b2"]["scale"] = {"value": -1, "tracker": True, "policy": {}}
            else:
                state["first"] = torch.ones(1)
            with self.assertRaises(ValueError):
                opt.load_state_dict(data)
            self.assertIs(opt.param_groups[0]["params"][0], p)
            self.check_close(opt.state[p]["third"], saved["state"][0]["third"])
        opt.step()
        self.assertEqual(opt.state[p]["step"], 2)

    def test_reject_invalid_options(self):
        p = torch.ones(3, requires_grad=True)
        for options in (dict(algorithm="adagrad", momentum=.9), dict(algorithm="sgd", nesterov=True),
                        dict(algorithm="adam", betas=(1., .9)), dict(algorithm="rmsprop", alpha=1.),
                        dict(algorithm="lion", eps=.1), dict(algorithm="sgd", dampening=.5),
                        dict(clipping=3.), dict(lr=-1.), dict(foo=.1), dict(amsgrad=1),
                        dict(dynamic_scale=DynamicScale(), skip_nonfinite=False)):
            with self.assertRaises((TypeError, ValueError)):
                Optimizer(self.session, [p], **options)
        with self.assertRaises(ValueError):
            DynamicScale(growth=1.)
        with self.assertRaises(ValueError):
            Clipping(norm="other")
