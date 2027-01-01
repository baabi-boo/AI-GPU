# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import product
import json
import re
from threading import Event
import unittest
from unittest.mock import patch

from aigpu_serve import InvalidModel, InvalidRequest, ResourceLimit, Sampling
from aigpu_serve.guided import CompileLimits, GuideCache, Vocabulary, compile_guide, pattern
from aigpu_serve.protocol import Endpoint
from aigpu_serve.tokenizer import ByteTokenizer

from service_fixture import Alphabet, body, chat_body, make_endpoint, service
from test_http import frames, host, send


class Syntax(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.codec = ByteTokenizer()
        cls.vocab = Vocabulary(cls.codec)
        cls.opts = Sampling(max_tokens=48, eos=(2,))

    def test_compare_fullmatch(self):
        corpus = ["".join(s) for size in range(4) for s in product("0ab!?éβ\n", repeat=size)]
        corpus.extend(["test!", "Hello_b", "😀\n", "\r\n", "A3 ", "c0-0", "?", "?!a", "あ", "cab",
                       "1.33", "-0.789", "aa00010", "é?ab", "\\.", "()[]{}", "bβé", "x\n", "*", "_"])
        sources = [
            r"[a-b!]+", r"[^\w]", "(?:[a-z]?|βé)+", "^a?b*$", "ab?c?", r"[\d?!]{0,2}",
            r"a.{0,2}", r"(a|b)*a", r"\w{1,5}", r"(\S|\t)+", r"[\W_]*", r"[^\s\d]*",
            r"(\d|a)+0{2,}", r"[\x30-\x39]+", r"[\u00e9-β]", r"\U0001f600.?", r"\s+",
            r"\D*", r"\(.*\)", r"\(\)\[\]\{\}", r"\+?\\\.", r"[]abc]*", r"[-a-z]+",
            r"\?|\!", r"\x00|\r?\n", r"a{2}|b{0}", r"(a|b|){1,3}", "ab|bc|",
            r"-?(0|[1-9]\d*)\.\d{2,3}", r"((a|b)?){2,}", r"\a",
            r"\x21\?\w", r"[^\S]+", r"[\b\t]", r"\^|\$|\\", "😀{2,3}", "", "(?:)",
        ]
        for source in sources:
            with self.subTest(source=source):
                graph = compile_guide(pattern(source), self.vocab, self.opts)
                reference = re.compile(source, re.ASCII)
                for word in corpus:
                    want = reference.fullmatch(word) is not None
                    self.assertEqual(graph.accepts(self.codec.encode(word)), want, (word, source))

    def test_hex_controls(self):
        source = r"\t\n\f\r\v\a\b"
        with self.assertRaises(InvalidRequest):
            pattern(source)
        graph = compile_guide(pattern(source[:-2] + r"[\b]"), self.codec, self.opts)
        self.assertTrue(graph.accepts(self.codec.encode("\t\n\f\r\v\a\b")))

    def test_invalid(self):
        for source in (1, {}, [], "\ud800", "[", "[^", "[]", "[ab", "[z-a]", "[[abc]]", r"[a-\w]",
                       r"[\d-9]", r"[\s-\S]", r"[a&&b]", r"\bX", r"[\uDFFF]", r"\U00110000",
                       r"\1", r"(a)\1", r"\x", r"\x2", r"\u0XX0", r"\d++", "(", ")",
                       "a(", "?", "a{", "a}", "a{,1}", "a{2,1}", "a{100000}", "{1}", "xy]",
                       "*", "x**", "x+?", "x{2}+", "(?P<n>.)", "(?=a)", "(?!a)", "(?i:a)",
                       "(?<=a)b", "b$c", "b^", "a|^b", "\\", r"\N{LATIN SMALL LETTER B}"):
            with self.subTest(source=source), self.assertRaises(InvalidRequest):
                pattern(source)

    def test_bounds(self):
        with self.assertRaises(ResourceLimit):
            pattern("(" * 40 + ")" * 40)
        with self.assertRaises(InvalidRequest):
            pattern("é" * 4097)
        with self.assertRaises(ResourceLimit):
            compile_guide(pattern("(a{4096}){4096}"), self.codec, self.opts)
        with self.assertRaises(ResourceLimit):
            compile_guide(pattern("(a|b)*a(a|b){11}"), self.codec, self.opts,
                          limits=CompileLimits(byte_states=50))


class Cache(unittest.TestCase):
    def setUp(self):
        self.codec = ByteTokenizer()
        self.opts = Sampling(eos=(2,), max_tokens=10)

    def test_hard_keys_and_eviction(self):
        cache = GuideCache(self.codec, entries=2)
        original = cache.regex("a", self.opts)
        cache.regex("b", self.opts)
        original.rows = ()
        kept = cache.regex("a", replace(self.opts, seed=44, bias=((100, 60.),)))
        self.assertTrue(kept.accepts([100]))
        cache.regex("b", replace(self.opts, max_tokens=12))
        cache.regex("a", self.opts)
        stats = cache.snapshot()
        self.assertEqual(stats["entries"], 2)
        self.assertEqual(stats["counters"]["hits"], 2)
        self.assertEqual(stats["counters"]["compiled"], 3)
        self.assertEqual(stats["counters"]["evictions"], 1)
        self.assertGreater(stats["items"], 0)
        self.assertEqual(stats["vocabulary_bytes"], 256)
        cache.clear()
        self.assertEqual(cache.snapshot()["items"], 0)
        self.assertEqual(cache.snapshot()["vocabulary_bytes"], 0)
        self.assertTrue(kept.accepts([100]))

    def test_limit_and_invalid_calls(self):
        cache = GuideCache(self.codec, entries=2, items=1)
        ok = cache.regex("a", self.opts)
        self.assertTrue(ok.accepts([100]))
        with self.assertRaises(InvalidRequest):
            cache.regex("a+", replace(self.opts, blocked=(100,)))
        with self.assertRaises(InvalidRequest):
            cache.regex("[", self.opts)
        snapshot = cache.snapshot()
        self.assertEqual(snapshot["counters"]["failures"], 2)
        self.assertEqual(snapshot["entries"], 0)
        self.assertEqual(snapshot["counters"]["bypasses"], 1)
        cache = GuideCache(self.codec, items=13)
        for value in "abc":
            cache.regex(value, self.opts)
        self.assertEqual(cache.snapshot()["entries"], 2)
        with self.assertRaises(InvalidModel):
            Endpoint("demo", ByteTokenizer(), 32, guides=cache)

    def test_cached_validation(self):
        cache = GuideCache(self.codec)
        invalid = replace(self.opts, bias=((self.codec.vocab, 1.),))
        with self.assertRaisesRegex(InvalidRequest, "biased token"):
            cache.regex("a", invalid)
        cache.regex("a", self.opts)
        with self.assertRaisesRegex(InvalidRequest, "biased token"):
            cache.regex("a", invalid)
        self.assertEqual(cache.snapshot()["counters"]["hits"], 0)

    def test_shared_misses_and_nonblocking_reads(self):
        waiting, released = Event(), Event()
        cache = GuideCache(self.codec)
        cache.regex("b", self.opts)

        def pause(source):
            waiting.set()
            self.assertTrue(released.wait(4))
            return pattern(source)

        with patch("aigpu_serve.guided.catalog.pattern", side_effect=pause) as compile_call:
            with ThreadPoolExecutor(max_workers=5) as pool:
                jobs = [pool.submit(cache.regex, "a", self.opts) for _ in range(4)]
                try:
                    self.assertTrue(waiting.wait(4))
                    cached = pool.submit(cache.regex, "b", self.opts).result(timeout=3)
                    self.assertTrue(cached.accepts([101]))
                    self.assertEqual(cache.snapshot()["entries"], 1)
                finally:
                    released.set()
                results = [task.result(timeout=5) for task in jobs]
        self.assertEqual(compile_call.call_count, 1)
        self.assertEqual(len({id(r) for r in results}), 4)
        self.assertEqual(cache.snapshot()["counters"]["hits"], 4)


class Protocol(unittest.TestCase):
    def test_invalid_mixes(self):
        endpoint = make_endpoint(Alphabet())
        for changes in (dict(guided_regex=[]), dict(guided_regex="a{8}"), dict(stop="z"),
                        dict(guided_choice=["x"]), dict(no_repeat_ngram_size=2),
                        dict(allowed_token_ids=[100]), dict(guided_regex="🙈", max_tokens=3)):
            with self.subTest(changes=changes), self.assertRaises(InvalidRequest):
                endpoint.plan(body(**{"guided_regex": "x", **changes}))

    def test_service_mixed_groups(self):
        with service() as api:
            request = body(prompt=["a", "p"], n=3, guided_regex=r"[a-z]{2,3}\d?", logprobs=5)
            reply = api.complete(request)
            values = [row["text"] for row in reply["choices"]]
            self.assertEqual(values, ["bcd"] * 3 + ["qrs"] * 3)
            self.assertEqual(reply["usage"]["completion_tokens"], 24)
            self.assertEqual(api.complete(body(guided_regex=""))["choices"][0]["text"], "")
            self.assertEqual(api.endpoint.guides.snapshot()["entries"], 2)
            forced = api.complete(body(guided_regex="[abc]+", allowed_token_ids=[2, 102],
                                       min_tokens=3, max_tokens=3))
            self.assertEqual(forced["choices"][0]["text"], "ccc")
            self.assertEqual(forced["choices"][0]["finish_reason"], "length")

    def test_streaming_usage_and_stats(self):
        with host() as server:
            req = chat_body(guided_regex=r"(π|Λ)\d{2}", stream=True, logprobs=True, top_logprobs=5,
                            stream_options={"include_usage": True})
            for _ in range(2):
                status, raw = send(server, "/v1/chat/completions", req)
                self.assertEqual(status.status, 200)
                *chunks, summary = frames(raw)
                text = "".join(x["choices"][0]["delta"].get("content", "") for x in chunks)
                self.assertIsNotNone(re.fullmatch(req["guided_regex"], text, re.ASCII))
                self.assertEqual(summary["usage"]["completion_tokens"], 5)
            stats = json.loads(send(server, "/stats")[1])["guides"]
            self.assertEqual(stats["counters"]["hits"], 1)
            metrics = send(server, "/metrics")[1]
            self.assertIn(b"aigpu_serve_guide_compiled_total 1", metrics)
            self.assertNotIn("π".encode(), metrics)
            self.assertEqual(send(server, "/v1/completions", body(guided_regex="("))[0].status, 400)
            self.assertEqual(send(server, "/v1/completions", body(guided_regex="a{30000}"))[0].status, 429)


if __name__ == "__main__":
    unittest.main()
