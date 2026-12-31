# SPDX-License-Identifier: Apache-2.0
"""Compare an atomic mixed-rule B2 update with independent PyTorch optimizer calls."""

from copy import deepcopy
import json
import os

import torch

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.optim import Clipping, DynamicScale, Optimizer


def exercise(session, *, device="aigpu:1"):
    torch.manual_seed(106)
    host = [torch.randn(i, 3, requires_grad=True) for i in (2, 3, 4)]
    trial = [p.detach().to(device, copy=True).requires_grad_() for p in host]
    expected = [
        torch.optim.AdamW([host[0]], lr=.025, weight_decay=.1, amsgrad=True),
        torch.optim.SGD([host[1]], lr=.07, momentum=.6, nesterov=True),
        torch.optim.RMSprop([host[2]], lr=.002, alpha=.88, momentum=.5, centered=True),
    ]
    actual = Optimizer(session, [
        {"params": [trial[0]], "lr": .025, "weight_decay": .1, "amsgrad": True},
        {"params": [trial[1]], "algorithm": "sgd", "lr": .07, "momentum": .6, "nesterov": True},
        {"params": [trial[2]], "algorithm": "rmsprop", "lr": .002, "alpha": .88,
         "momentum": .5, "centered": True},
    ], clipping=Clipping(.85, max_value=1.25), dynamic_scale=DynamicScale(initial=8, interval=2))
    reports = []
    errors = []
    for iteration in range(4):
        for param, value in zip(host, trial, strict=True):
            param.grad = torch.randn_like(param)
            value.grad = (param.grad * actual.get_scale()).to(device)
        if iteration == 2:
            trial[1].grad[1, 2] = float("inf")
        before = [t.detach().cpu().clone() for t in trial]
        state = deepcopy(actual.state_dict())
        estimate = actual.estimate()
        actual.step()
        result = actual.last_report
        reports.append(result.as_record())
        assert estimate == result.footprint == session.calls()[-1].footprint
        if iteration == 2:
            assert result.skipped and result.nonfinite == 1
            assert result.first_parameter == (1, 0) and result.first_nonfinite == 11
            observed = actual.state_dict()["state"]
            assert observed.keys() == state["state"].keys()
            for index, snapshot in state["state"].items():
                assert observed[index].keys() == snapshot.keys()
                for name, value in snapshot.items():
                    if isinstance(value, torch.Tensor):
                        torch.testing.assert_close(observed[index][name], value, rtol=0, atol=0)
                    else:
                        assert observed[index][name] == value
            torch.testing.assert_close([t.detach().cpu() for t in trial], before, rtol=0, atol=0)
        else:
            assert not result.skipped
            torch.nn.utils.clip_grad_value_(host, 1.25)
            norm = torch.nn.utils.clip_grad_norm_(host, .85)
            assert abs(result.norm - norm.item()) <= 1e-5
            for optimizer in expected:
                optimizer.step()
        error = max(float((v.detach().cpu() - x.detach()).abs().max())
                    for x, v in zip(host, trial, strict=True))
        torch.testing.assert_close([t.detach().cpu() for t in trial], host, atol=2e-6, rtol=3e-6)
        errors.append(error)
        # Exercise state restoration after both accepted and skipped steps.
        actual.load_state_dict(actual.state_dict())
    assert [r["next_scale"] for r in reports] == [8., 16., 8., 8.]
    return {"errors": errors, "steps": reports, "run": session.stats()}


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as backend:
            print(json.dumps(exercise(backend)), flush=True)
