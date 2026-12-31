# SPDX-License-Identifier: Apache-2.0
"""Small deterministic Predictor and configured HTTP API fixtures."""

from contextlib import contextmanager
import threading

import numpy as np

from aigpu_serve import Engine, Geometry, Limits, NumericalError
from aigpu_serve.chat import ChatTemplate
from aigpu_serve.completions import Completions
from aigpu_serve.dispatch import Dispatcher, DispatchLimits
from aigpu_serve.protocol import ApiLimits, Endpoint
from aigpu_serve.tokenizer import ByteTokenizer


class Alphabet:
    """Advance the final byte of each input. EOS for '~' and repeat for '!'."""

    geometry = Geometry(1, 1, 2, 2, 4, "f32")
    vocab = 264
    context = 192

    def __init__(self, *, blocked=False, failure=None):
        self.calls = []
        self.failure = failure
        self.entered = threading.Event()
        self.release = threading.Event()
        if not blocked:
            self.release.set()

    def forward(self, batch):
        self.calls.append(batch.sequences)
        self.entered.set()
        if not self.release.wait(8):
            raise RuntimeError("worker test barrier expired")
        if self.failure == "first" or self.failure == "late" and len(self.calls) > 1:
            raise NumericalError("sensitive internal message")
        kv = np.column_stack((batch.token_ids, batch.positions)).astype("f4")[:, None, :]
        batch.kv.write_batch(0, kv, -kv)
        out = np.full((batch.rows, self.vocab), -15., "f4")
        for row, token in enumerate(batch.token_ids[batch.logit_ids]):
            current = int(token) - 3
            nxt = 2 if current == ord("~") else token if current == ord("!") else 3 + (current + 1) % 256
            # Undefined padding rows and non-terminal controls must be masked.
            out[row, :2] = 41.
            out[row, 259:] = 42.
            out[row, nxt] = 10.
            out[row, 65] = 4.
        return out


def make_endpoint(model, *, limits=ApiLimits(), chat=True, name="local/b2"):
    codec = ByteTokenizer(vocab=model.vocab)
    template = ChatTemplate(codec, "plain") if chat else None
    return Endpoint(name, codec, model.context, chat=template, limits=limits)


@contextmanager
def service(model=None, *, limits=ApiLimits(), dispatch=DispatchLimits(), chat=True):
    model = Alphabet() if model is None else model
    endpoint = make_endpoint(model, limits=limits, chat=chat)

    def create():
        return Engine(model, pages=256, prefix_pages=40, audit=True,
                      limits=Limits(max_batch=12, token_budget=48, prefill_chunk=32))

    with Dispatcher(create, limits=dispatch) as owner:
        try:
            yield Completions(endpoint, owner)
        finally:
            model.release.set()


def body(**kw):
    return {"model": "local/b2", "prompt": "a", "max_tokens": 5, "temperature": 0, **kw}


def chat_body(**kw):
    return {"model": "local/b2", "messages": [{"role": "user", "content": "Answer?"}],
            "max_completion_tokens": 6, "temperature": 0, **kw}
