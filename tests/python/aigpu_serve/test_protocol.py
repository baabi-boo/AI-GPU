# SPDX-License-Identifier: Apache-2.0
import unittest

from aigpu_serve import InvalidModel, InvalidRequest, NotFound, ResourceLimit, StateError
from aigpu_serve.completions import Completions
from aigpu_serve.engine import DeadlineExceeded
from aigpu_serve.protocol import ApiLimits, Endpoint, encode_json, read_json
from aigpu_serve.tokenizer import ByteTokenizer
from service_fixture import Alphabet, body, chat_body, make_endpoint, service


class Parsing(unittest.TestCase):
    def setUp(self):
        self.endpoint = make_endpoint(Alphabet())

    def test_document(self):
        self.assertEqual(read_json(encode_json({"message": "λ"})), {"message": "λ"})
        for invalid in (b"[]", b"123", b"{", b'{"x":NaN}', b'{"x":1e999}',
                        b'{"x":-Infinity}', b'{"x":1,"x":2}', b'"\\xff"', b'{"k":{"z":3,"z":3}}'):
            with self.assertRaises(InvalidRequest):
                read_json(invalid)
        invalid = read_json(b'{"prompt":"\\ud800","model":"local/b2"}')
        with self.assertRaises(InvalidRequest):
            self.endpoint.plan(invalid)

    def test_prompts(self):
        values = ("a", [100], ["a", "b"], [[100], [101]])
        for source in values:
            result = self.endpoint.plan(body(prompt=source, echo=True, n=2, seed=-1))
            self.assertEqual(result.prompts[0].echo, "a")
            self.assertEqual(result.jobs[0].prompt, (100,))
            self.assertEqual(result.jobs[0].sampling.seed, (1 << 64) - 1)
            self.assertEqual(result.jobs[1].sampling.seed, 0)
            self.assertEqual(len(result.jobs), len(result.prompts) * 2)
            self.assertEqual(len(set(job.name for job in result.jobs)), len(result.jobs))
            self.assertEqual(result.jobs[-1].sampling.eos, (2,))
            self.assertTrue({0, 1, 259, 260, 261, 262, 263} <= set(result.jobs[0].sampling.blocked))
        prompt = self.endpoint.plan(body(prompt="a" * 188))
        self.assertEqual(prompt.jobs[0].context, 192)

    def test_invalid(self):
        options = [
            dict(prompt=x) for x in (None, [], {}, [True], [[3], [1, 263]], [1, "x"], [[3], 1],
                                     [""], [None], ["x"] * 9, "a" * 189)
        ] + [dict(n=0), dict(n="3"), dict(n=17), dict(n=9, prompt=["a", "b"]),
             dict(max_tokens=0), dict(logprobs=True), dict(echo=True, logprobs=1),
             dict(stop_token_ids=[333]), dict(allowed_token_ids=[0]), dict(allowed_token_ids=[]),
             dict(logit_bias={"01": 1}), dict(logit_bias={"abc": 1}), dict(logit_bias={"1": 101}),
             dict(logit_bias={1: 1}), dict(stream_options={}), dict(stream=0), dict(stop=123),
             dict(top_p=0), dict(top_p=1.1), dict(temperature=3), dict(seed=1 << 64),
             dict(temperature="0"), dict(unknown=5), dict(user=""), dict(timeout=301)]
        for changes in options:
            with self.subTest(changes=changes), self.assertRaises(InvalidRequest):
                self.endpoint.plan(body(**changes))
        with self.assertRaises(NotFound):
            self.endpoint.plan(body(model="other"))
        with self.assertRaises(InvalidRequest):
            Endpoint("../a", ByteTokenizer(), 32)

    def test_invalid_chat(self):
        for change in (dict(messages=[]), dict(max_tokens=4), dict(tools=[]),
                       dict(response_format={"type": "json_object"}),
                       dict(top_logprobs=2), dict(logprobs=1), dict(logprobs=True, top_logprobs=21)):
            with self.subTest(change=change), self.assertRaises(InvalidRequest):
                self.endpoint.plan(chat_body(**change), chat=True)
        with service(chat=False) as api:
            with self.assertRaises(InvalidRequest):
                api.complete(chat_body(), chat=True)

    def test_guidance(self):
        for change in (dict(guided_choice=[]), dict(guided_choice=["a"] * 1025),
                       dict(guided_choice=["too long"]), dict(guided_choice=[{}]),
                       dict(guided_choice=["yes"], stop="e"), dict(guided_choice=["a"], min_tokens=2),
                       dict(guided_choice=["a"], allowed_token_ids=[100])):
            with self.assertRaises(InvalidRequest):
                self.endpoint.plan(body(**change))
        plan = self.endpoint.plan(body(guided_choice=["a", "ab", "c"]))
        self.assertEqual(plan.jobs[0].grammar.allowed(0), (100, 102))

    def test_aggregate_limits(self):
        endpoint = make_endpoint(Alphabet(), limits=ApiLimits(total_tokens=15, score_entries=10))
        with self.assertRaises(ResourceLimit):
            endpoint.plan(body(n=3))
        with self.assertRaises(ResourceLimit):
            endpoint.plan(body(logprobs=2))
        with self.assertRaises(InvalidRequest):
            ApiLimits(default_tokens=8, max_tokens=4)


class CompletionTests(unittest.TestCase):
    def test_full(self):
        with service() as api:
            result = api.complete(body(prompt=["a", "p"], n=2, echo=True))
            self.assertTrue(result["id"].startswith("cmpl-"))
            self.assertEqual(result["object"], "text_completion")
            self.assertEqual([item["text"] for item in result["choices"]],
                             ["abcdef", "abcdef", "pqrstu", "pqrstu"])
            self.assertEqual(result["usage"]["total_tokens"], 22)
            self.assertEqual(result["usage"]["completion_tokens"], 20)
            self.assertEqual(result["usage"]["prompt_tokens"], 2)
            self.assertTrue(all(row["finish_reason"] == "length" for row in result["choices"]))
            self.assertEqual(api.complete(body(prompt="~"))["choices"][0]["text"], "")
            self.assertEqual(api.complete(body(prompt="~"))["usage"]["completion_tokens"], 1)

    def test_stop_race(self):
        with service() as api:
            # Consumer speed may allow an extra decode to be submitted.
            # Stop matching must keep API-visible content and counts stable.
            for _ in range(6):
                response = api.complete(body(prompt=["a", "g"], stop=["de", "ef"], max_tokens=12))
                self.assertEqual(response["choices"][0]["text"], "bc")
                self.assertEqual(response["choices"][0]["finish_reason"], "stop")
                self.assertEqual(response["choices"][1]["text"], "hijklmnopqrs")
                self.assertEqual(response["usage"]["completion_tokens"], 16)
            self.assertTrue(api.dispatcher.wait_idle(1))

    def test_first_match_and_token_stop(self):
        with service() as api:
            result = api.complete(body(stop="b", logprobs=2))
            self.assertEqual(result["usage"]["completion_tokens"], 1)
            self.assertEqual(result["choices"][0]["logprobs"]["tokens"], [])
            result = api.complete(body(stop_token_ids=[ord("c") + 3]))
            self.assertEqual(result["choices"][0]["text"], "b")
            self.assertEqual(result["choices"][0]["finish_reason"], "stop")
            self.assertEqual(result["usage"]["completion_tokens"], 2)

    def test_typed_logs(self):
        with service() as api:
            result = api.complete(body(logprobs=2))
            logs = result["choices"][0]["logprobs"]
            self.assertEqual(logs["text_offset"], list(range(5)))
            self.assertEqual(logs["tokens"], list("bcdef"))
            for token, row in zip(logs["tokens"], logs["top_logprobs"]):
                self.assertIn(token, row)
                self.assertGreaterEqual(row[token], max(row.values()))
            chat = api.complete(chat_body(guided_choice=["🌠"], logprobs=True, top_logprobs=3), chat=True)
            option = chat["choices"][0]
            self.assertEqual(option["message"], {"content": "🌠", "role": "assistant"})
            self.assertEqual(b"".join(bytes(entry["bytes"]) for entry in option["logprobs"]["content"]),
                             "🌠".encode())

    def test_stream(self):
        with service() as api:
            stream = list(api.stream(body(stream=True, prompt=["a", "e"], n=2, logprobs=3,
                                          stream_options={"include_usage": True})))
            self.assertEqual(len({msg["id"] for msg in stream}), 1)
            self.assertEqual(stream[-1]["choices"], [])
            self.assertEqual(stream[-1]["usage"]["completion_tokens"], 20)
            replies = [""] * 4
            terminal = []
            for msg in stream[:-1]:
                self.assertIsNone(msg["usage"])
                for choice in msg["choices"]:
                    i = choice["index"]
                    self.assertEqual(choice["logprobs"]["text_offset"], [len(replies[i])])
                    replies[i] += choice["text"]
                    if choice["finish_reason"]:
                        terminal.append(i)
            self.assertEqual(sorted(terminal), list(range(4)))
            self.assertEqual(replies, ["bcdef"] * 2 + ["fghij"] * 2)

    def test_chat_stream(self):
        with service() as api:
            output = api.stream(chat_body(stream=True, guided_choice=["ok"]), chat=True)
            choices = []
            for record in output:
                self.assertTrue(record["id"].startswith("chatcmpl-"))
                self.assertEqual(record["object"], "chat.completion.chunk")
                self.assertNotIn("usage", record)
                choices.extend(record["choices"])
            self.assertEqual(choices[0]["delta"]["role"], "assistant")
            self.assertEqual("".join(v["delta"].get("content", "") for v in choices), "ok")
            self.assertEqual(choices[-1]["finish_reason"], "stop")
            self.assertEqual(choices[-1]["delta"], {})

    def test_cross_call_reproducibility(self):
        with service() as api:
            opts = body(temperature=1., top_k=3, presence_penalty=.5,
                        seed=10, logit_bias={"65": 6}, max_tokens=15)
            full = api.complete(opts)
            stream = list(api.stream(dict(opts, stream=True)))
            self.assertEqual("".join(x["choices"][0]["text"] for x in stream),
                             full["choices"][0]["text"])

    def test_deadline_and_cancellation(self):
        model = Alphabet(blocked=True)
        with service(model) as api:
            with api.start(body(stream=True, timeout=.1)) as call:
                stream = call.chunks(heartbeat=.01)
                self.assertIsNone(next(stream))
                with self.assertRaises(DeadlineExceeded):
                    list(stream)
            model.release.set()
            self.assertTrue(api.dispatcher.wait_idle(2))
            self.assertEqual(api.dispatcher.snapshot()["dispatch"]["outstanding"], 0)

    def test_response_limits(self):
        with service(limits=ApiLimits(output_bytes=128)) as api:
            with self.assertRaises(ResourceLimit):
                api.complete(body())
            with self.assertRaises(ResourceLimit):
                list(api.stream(body(stream=True)))
            with self.assertRaises(InvalidModel):
                Completions(Endpoint("wrong", ByteTokenizer(), 32), api.dispatcher)
        with service() as api:
            with api.start(body()) as call:
                self.assertEqual(call.response()["choices"][0]["text"], "bcdef")
                with self.assertRaises(StateError):
                    call.response()
            with self.assertRaises(InvalidRequest):
                api.complete(body(stream=True))
            with self.assertRaises(InvalidRequest):
                list(api.stream(body()))
