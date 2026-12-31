# SPDX-License-Identifier: Apache-2.0
"""Live comparison of packed casts, peer history and straight-through adjoints."""

import json
import os

import torch

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.precision import Quantizer, Recipe, encode, report


def trial(session):
    value = torch.tensor([[.25, .125, -.75, .03125, -1.125],
                          [2., -.9, 0., .22, .4]], device="aigpu:1", requires_grad=True)
    policy = Recipe("nvfp4", history=2, mode="delayed_rms", power_of_two=True)
    a = encode(session, value, policy, columns=True, restore_columns=True, peers=(1.5,))
    b = encode(session, value * 9., a.history, columns=True, restore_columns=True, peers=(12.,))
    matrices = []
    for result in a, b:
        for plane, restored in ((result.rows, result.restored),
                                (result.columns, result.restored_columns)):
            torch.testing.assert_close(plane.dequantize(), restored, rtol=0, atol=0)
            matrices.append(dict(payload=plane.payload.tolist(), scales=plane.scales.tolist(),
                                 used=plane.scale, history=result.history.as_record()))
    if b.rows.scale == b.history.scale:
        raise AssertionError("expected a delayed scale transition")
    quant = Quantizer(session, Recipe("e4m3fn", margin=1), gradient=Recipe("mxe2m3"),
                      gradient_columns=True)
    projected = quant(value, peers=(2.5,))
    projected.backward(value.detach() * .13)
    evidence = report(quant)["bank"]["streams"]
    for observation in evidence.values():
        observation["last"].pop("footprint")
    return dict(matrices=matrices, result=projected.detach().cpu().tolist(),
                gradient=value.grad.cpu().tolist(), streams=evidence)


def main():
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    library = os.environ["AIGPU_TORCH_LIBRARY"]
    with Session(library) as host:
        expected = trial(host)
    with Session(library, os.environ["AIGPU_TORCH_MODULE"]) as native:
        result = trial(native)
        if result != expected:
            raise AssertionError((result, expected))
        print(json.dumps(dict(stats=native.stats(), streams=result["streams"],
                              gradient=result["gradient"]), allow_nan=False))


if __name__ == "__main__":
    main()
