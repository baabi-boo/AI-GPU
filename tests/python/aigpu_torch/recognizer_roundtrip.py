# SPDX-License-Identifier: Apache-2.0
"""Train a small CTC recognizer and compare the entire step with a PyTorch graph."""

import json
import os

import torch
from torch import nn

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech.models import Classifier, Encoder, Recognizer, Stage
from aigpu_torch.speech.text import Vocabulary


def run(session):
    torch.manual_seed(72)
    cpu = nn.GRU(2, 2, batch_first=True)
    projection = nn.Linear(2, 3)
    model = Recognizer(Encoder(session, 2, [Stage(2)], device="aigpu:1"),
                       Vocabulary(["", "a", "b"]),
                       classifier=Classifier(session, 2, 3, device="aigpu:1"))
    model.encoder.layers[0].load_state_dict(cpu.state_dict())
    model.classifier.head.load_state_dict(projection.state_dict())
    x = torch.randn(1, 3, 2, requires_grad=True)
    z = x.detach().to("aigpu:1").requires_grad_()
    logits = projection(cpu(x)[0])
    expected = nn.functional.ctc_loss(logits.log_softmax(2).transpose(0, 1), torch.tensor([[1]]),
                                      torch.tensor([3]), torch.tensor([1]))
    observed = model(z, ["a"])
    expected.backward()
    observed.backward()

    def diff(a, b):
        torch.testing.assert_close(a.detach().cpu(), b.detach(), atol=6.e-6, rtol=2.e-5)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    reference = dict(input=x, **{"encoder.layers.0." + k: v for k, v in cpu.named_parameters()},
                     **{"classifier.head." + k: v for k, v in projection.named_parameters()})
    device = dict(input=z, **dict(model.named_parameters()))
    assert reference.keys() == device.keys()
    gradients = {k: diff(device[k].grad, v.grad) for k, v in reference.items()}
    assert session.stats()["completed"] == 6 and session.stats()["pullbacks"] == 3
    return dict(loss=diff(observed, expected), gradients=gradients, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
