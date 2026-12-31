# SPDX-License-Identifier: Apache-2.0
"""Loopback OpenAI Python client against a real, local two-layer checkpoint."""

import asyncio
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import httpx
from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel, Field

from aigpu_serve import Decoder, Limits, ModelOptions
from aigpu_serve.chat import ChatTemplate
from aigpu_serve.completions import Completions
from aigpu_serve.dispatch import Dispatcher
from aigpu_serve.http_server import HttpOptions, LocalServer
from aigpu_serve.protocol import Endpoint
from aigpu_serve.tokenizer import ByteTokenizer
from model_fixture import base, export


class Response(BaseModel):
    answer: Literal["ok", "later"]
    priority: int = Field(ge=1, le=5)
    ready: bool


async def concurrent(url, name, key):
    async with AsyncOpenAI(base_url=url, api_key=key, max_retries=0,
                           http_client=httpx.AsyncClient(trust_env=False)) as client:
        async def one(index):
            goal = f"回答{index}"
            iterator = await client.chat.completions.create(
                model=name, messages=[{"role": "user", "content": f"Question {index}?"}],
                stream=True, max_tokens=12, seed=17 + index,
                extra_body={"guided_choice": [goal]}, stream_options={"include_usage": True})
            answer = ""
            usage = None
            async for chunk in iterator:
                if chunk.choices:
                    answer += chunk.choices[0].delta.content or ""
                if chunk.usage:
                    usage = chunk.usage
            if answer != goal or usage is None or usage.completion_tokens != len(goal.encode()) + 1:
                raise AssertionError((answer, usage))
            return answer

        results = await asyncio.gather(*(one(i) for i in range(10)))
        print("verified", len(results), "concurrent chat streams")


def check(url, name, key):
    with OpenAI(base_url=url, api_key=key, max_retries=0,
                http_client=httpx.Client(trust_env=False)) as client:
        if client.models.list().data[0].id != name or client.models.retrieve(name).id != name:
            raise AssertionError("model discovery failed")
        full = client.completions.create(model=name, prompt=["start", "other"], temperature=0,
                                         max_tokens=6, logprobs=3, n=2, seed=17)
        stream = client.completions.create(model=name, prompt=["start", "other"], temperature=0,
                                           max_tokens=6, logprobs=3, n=2, seed=17,
                                           stream=True, stream_options={"include_usage": True})
        answers = [""] * 4
        usage = None
        for chunk in stream:
            for option in chunk.choices:
                answers[option.index] += option.text
            if chunk.usage:
                usage = chunk.usage
        if answers != [row.text for row in full.choices] or not usage:
            raise AssertionError("completion stream diverged")
        if usage.total_tokens != full.usage.total_tokens or usage.prompt_tokens != 10:
            raise AssertionError("wrong prompt accounting")
        print("matched four unconstrained greedy text completions and usage", usage.total_tokens)
        prompt = [{"role": "system", "content": "Answer briefly."},
                  {"role": "user", "content": "Say hello."}]
        expected = "hi🌎"
        result = client.chat.completions.create(
            model=name, messages=prompt, max_completion_tokens=8, temperature=0,
            logprobs=True, top_logprobs=2, extra_body={"guided_choice": [expected]})
        choice = result.choices[0]
        if choice.message.content != expected or choice.finish_reason != "stop":
            raise AssertionError("wrong chat response")
        if b"".join(bytes(x.bytes) for x in choice.logprobs.content) != expected.encode():
            raise AssertionError("wrong Unicode byte alignment")
        print("matched chat bytes and finish", choice.finish_reason)
        parsed = client.chat.completions.parse(
            model=name, messages=prompt, max_completion_tokens=64,
            temperature=0, response_format=Response)
        item = parsed.choices[0].message
        if not isinstance(item.parsed, Response) or item.parsed != Response.model_validate_json(item.content):
            raise AssertionError("typed response and JSON disagree")
        print("validated typed JSON", item.content)
    asyncio.run(concurrent(url, name, key))


def main():
    with TemporaryDirectory() as tmp:
        directory = Path(tmp) / "checkpoint"
        data = base(vocab_size=259, max_position_embeddings=192)
        export(directory, data, seed=803, max_shard_bytes=16384)
        codec = ByteTokenizer()
        name = "local/llama"
        key = "local-test-only"
        endpoint = Endpoint(name, codec, 192, chat=ChatTemplate(codec, "plain", bos=True))

        @contextmanager
        def factory():
            with Decoder.open(directory, options=ModelOptions(page_size=4)) as model:
                with model.engine(pages=256, prefix_pages=48, audit=True,
                                  limits=Limits(max_batch=10, token_budget=64)) as engine:
                    yield engine

        with Dispatcher(factory) as dispatcher:
            api = Completions(endpoint, dispatcher)
            with LocalServer(api, HttpOptions(port=0, api_key=key)) as server:
                check(server.base_url, name, key)
                if not dispatcher.wait_idle(5):
                    raise AssertionError("requests still active")
                metrics = server.snapshot()
                if metrics["histograms"]["batch_size"]["max"] < 2:
                    raise AssertionError("expected co-batching")
                if not metrics["counters"]["cached_tokens"]:
                    raise AssertionError("no prefix hits")
                print("batch peak", metrics["histograms"]["batch_size"]["max"],
                      "cached", metrics["counters"]["cached_tokens"])


if __name__ == "__main__":
    main()
