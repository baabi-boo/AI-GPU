# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
from itertools import combinations, product
import json
import random
import unittest

from aigpu_serve import InvalidRequest, ResourceLimit, Sampling
from aigpu_serve.guided import GuideCache, Vocabulary, compile_guide, json_schema
from aigpu_serve.tokenizer import ByteTokenizer

from service_fixture import Alphabet, body, chat_body, make_endpoint, service
from test_http import frames, host, send


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def structured(schema, **kw):
    return {"type": "json_schema", "json_schema": {"name": "test_v1", "schema": schema, **kw}}


def record():
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "id": {"type": "integer", "minimum": 10, "maximum": 19},
            "city": {"enum": ["東京", "Rome"]},
            "active": {"type": "boolean"},
        },
        "required": ["id", "city", "active"],
    }


class JsonLanguage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.codec = ByteTokenizer()
        cls.vocab = Vocabulary(cls.codec)
        cls.options = Sampling(eos=(2,), max_tokens=128)

    def compile(self, spec):
        return compile_guide(json_schema(spec), self.vocab, self.options)

    def accepts(self, graph, source):
        return graph.accepts(self.codec.encode(source))

    def test_constant_and_enum_types(self):
        values = ["🐘", 'a"b', "\\", True, False, None, 0, 1, -2.5, 3.5e-6]
        graph = self.compile({"enum": values})
        for item in values:
            self.assertTrue(self.accepts(graph, compact(item)), item)
        for invalid in ("False", "'🐘'", "null0", "[true]", "{}", "2.5", "🐘", "012"):
            self.assertFalse(self.accepts(graph, invalid), invalid)
        graph = self.compile({"type": "number", "const": 24})
        self.assertTrue(self.accepts(graph, "24"))
        self.assertFalse(self.accepts(graph, "25"))
        self.assertFalse(self.accepts(graph, "024"))

    def test_signed_ranges(self):
        rng = random.Random(354)
        intervals = [(-10, -10), (-100, -9), (0, 0), (3, 102), (-2, 128), (-1000, 903),
                     (2298, 2345), (1690, 1723), (998, 1108), (7, 22222)]
        for a, b in intervals:
            graph = self.compile(dict(type="integer", minimum=a, maximum=b))
            points = list(range(a - 11, a + 11)) + list(range(b - 11, b + 11))
            points.extend(rng.randint(a - 200, b + 200) for _ in range(120))
            for value in points:
                self.assertEqual(self.accepts(graph, str(value)), a <= value <= b, (a, b, value))
        graph = self.compile(dict(type="integer", minimum=-10, exclusiveMinimum=-9,
                                  maximum=30, exclusiveMaximum=3))
        for value in range(-15, 40):
            self.assertEqual(self.accepts(graph, str(value)), -9 < value < 3)

    def test_i64(self):
        graph = self.compile(dict(type="integer"))
        bound = 1 << 63
        for value in [-bound, -bound + 1, -11, -1, 0, 1, 99, bound - 2, bound - 1]:
            self.assertTrue(self.accepts(graph, str(value)))
        for invalid in (str(-bound - 1), str(bound), "-0", "+1", "-03", "0.0", "-", "00", "1e4", ""):
            self.assertFalse(self.accepts(graph, invalid), invalid)

    def test_number(self):
        graph = self.compile(dict(type="number"))
        for value in ["0", "8", "-302", "-1.0", "2.718281828459045", "0.5e-7", "0E+01", "-0.0e99"]:
            self.assertTrue(self.accepts(graph, value), value)
        for invalid in (".1", "1.", "0002", "1e", "1.e7", "+.2", "+0", "1_1", "01", "NaN", "1e999"):
            self.assertFalse(self.accepts(graph, invalid), invalid)

    def test_unicode_string_sizes(self):
        graph = self.compile(dict(type="string", minLength=1, maxLength=3))
        for value in ("", "\x01", "\0x", "\r\n", "\b\t\f", "\x1f", "a\u0301", "é", "中🎂λ",
                      "abcd", "a🎂bc", "\\", '"', '\\\n"'):
            self.assertEqual(self.accepts(graph, compact(value)), 1 <= len(value) <= 3, value)
        for invalid in ['""', r'"\q"', r'"\u0"', r'"\ud800"', '"\t"', '"\n"', r'"\x61"', '"a"b"']:
            self.assertFalse(self.accepts(graph, invalid), invalid)
        self.assertTrue(self.accepts(graph, r'"\/"'))
        self.assertTrue(self.accepts(graph, r'"\u001e\u0003\t"'))
        zero = self.compile(dict(type="string", maxLength=0))
        self.assertTrue(self.accepts(zero, '""'))
        self.assertFalse(self.accepts(zero, '"a"'))

    def test_arrays_and_nullable(self):
        spec = {"type": "array", "items": {"type": ["null", "integer"], "minimum": 1, "maximum": 2},
                "minItems": 1, "maxItems": 3}
        graph = self.compile(spec)
        for length in range(5):
            for row in product((1, 2, None, 3), repeat=length):
                self.assertEqual(self.accepts(graph, compact(row)), 1 <= length <= 3 and 3 not in row)
        self.assertTrue(self.accepts(self.compile({**spec, "minItems": 0, "maxItems": 0}), "[]"))
        for invalid in ("[1,]", "[1,,2]", "[1,2,,null]", "[3]", "[false]", "null"):
            self.assertFalse(self.accepts(graph, invalid))

    def test_ordered_optional_members(self):
        fields = ["first", "二", 'x"', "", "tail"]
        properties = {key: {"const": i} for i, key in enumerate(fields)}
        for required in ([], [""], ["first"], ["二", ""], ["tail"], fields):
            schema = dict(type="object", properties=properties, required=required, additionalProperties=False)
            graph = self.compile(schema)
            for n in range(6):
                for names in combinations(fields, n):
                    value = {key: fields.index(key) for key in names}
                    self.assertEqual(self.accepts(graph, compact(value)), set(required) <= set(names))
            for invalid in ('{,}', '{"first":0,}', '{,"tail":4}', '{"tail":4,"first":0}',
                            '{"first":0,"first":0}', '{"other":2}', '{"tail":0}'):
                self.assertFalse(self.accepts(graph, invalid))
        self.assertTrue(self.accepts(self.compile(dict(type="object", properties={})), "{}"))

    def test_defs_and_anyof(self):
        choice = {"$ref": "#/$defs/status"}
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$defs": {"code": {"enum": [200, 400]},
                      "status": {"anyOf": [{"$ref": "#/$defs/code"}, {"const": "unknown"}]}},
            "type": "object", "properties": {"code": choice, "reason": choice}, "required": ["code"],
        }
        snapshot = compact(schema)
        graph = self.compile(schema)
        self.assertEqual(compact(schema), snapshot)
        for value in (200, 400, "unknown", 500, None, []):
            self.assertEqual(self.accepts(graph, compact(dict(code=value, reason=400))),
                             value in (200, 400, "unknown"))

    def test_schema_misses_do_not_evict(self):
        cache = GuideCache(self.codec, entries=1)
        data = record()
        primed = cache.json(data, self.options)
        old = dict(id=11, city="Rome", active=True)
        self.assertTrue(self.accepts(primed, compact(old)))
        invalid = {**record(), "required": ["city", "city"]}
        with self.assertRaises(InvalidRequest):
            cache.json(invalid, self.options)
        cache.json(data, replace(self.options, seed=4))
        self.assertEqual(cache.snapshot()["counters"]["hits"], 1)
        data["properties"] = dict(reversed(list(data["properties"].items())))
        changed = cache.json(data, self.options)
        self.assertFalse(self.accepts(changed, compact(old)))
        self.assertTrue(self.accepts(primed, compact(old)))
        self.assertEqual(cache.snapshot()["counters"]["evictions"], 1)

    def test_reject_unsupported(self):
        bad = [
            [], None, True, {}, {1: 1}, {"type": "unsupported"}, {"type": "null", "title": 0},
            {"type": ["integer", "number"]}, {"type": ["null", "null"]}, {"anyOf": []},
            {"$schema": "wrong", "type": "null"}, {"const": 2, "enum": [2]}, {"const": {}},
            {"enum": []}, {"enum": [1, 1.]}, {"type": "integer", "const": True},
            {"type": "number", "minimum": 1}, {"type": "integer", "multipleOf": 2},
            {"type": "integer", "minimum": 1, "exclusiveMaximum": 1}, {"type": "integer", "minimum": 1.0},
            {"type": "integer", "maximum": 2 ** 63}, {"type": "number", "const": float("inf")},
            {"type": "string", "pattern": "a"}, {"type": "string", "minLength": 3, "maxLength": 1},
            {"type": "object"}, {"type": "object", "properties": {}, "additionalProperties": True},
            {"type": "object", "properties": {}, "required": ["x"]}, {"oneOf": [{"type": "null"}]},
            {"type": "array", "items": True}, {"type": "array"}, {"type": "array", "items": {}, "maxItems": 0},
            {"$defs": {"a": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"},
            {"$defs": {"a": {"not_supported": True}}, "type": "null"},
            {"$ref": "file.json#/test"}, {"$ref": "#/$defs/missing"}, {"const": "\udfff"},
        ]
        for spec in bad:
            with self.subTest(spec=spec), self.assertRaises(InvalidRequest):
                json_schema(spec)

    def test_resource_limits(self):
        schema = dict(type="boolean")
        for _ in range(31):
            schema = dict(type="array", items=schema)
        with self.assertRaises(ResourceLimit):
            self.compile(schema)
        with self.assertRaises(ResourceLimit):
            self.compile(dict(type="string", maxLength=2000))
        with self.assertRaises(InvalidRequest):
            json_schema({"description": "🌠" * 16384, "type": "null"})


class JsonEndpoints(unittest.TestCase):
    def test_chat_and_text(self):
        schema = record()
        with service() as api:
            chat = chat_body(response_format=structured(schema, strict=True), max_completion_tokens=48)
            reply = api.complete(chat, chat=True)
            obj = json.loads(reply["choices"][0]["message"]["content"])
            self.assertEqual(list(obj), ["id", "city", "active"])
            self.assertTrue(10 <= obj["id"] <= 19)
            self.assertIn(obj["city"], ("東京", "Rome"))
            self.assertIs(type(obj["active"]), bool)
            args = body(guided_json=schema, n=2, max_tokens=48)
            result = api.complete(args)
            self.assertEqual(api.endpoint.guides.snapshot()["counters"]["hits"], 1)
            for choice in result["choices"]:
                self.assertEqual(json.loads(choice["text"]), obj)
            self.assertNotIn("guided_json", chat)

    def test_chat_errors(self):
        endpoint = make_endpoint(Alphabet())
        schema = record()
        with self.assertRaisesRegex(InvalidRequest, "strict"):
            endpoint.plan(chat_body(response_format=structured({"const": 1}, strict=None)), chat=True)
        for fmt in (
            {"type": "json_object"}, {"type": "json_schema"}, {"type": "json_schema", "json_schema": {}},
            structured(schema, strict=False), structured(schema, name="bad name"), structured(True),
            structured(schema, unknown=True), structured(schema, description=0), structured(schema, strict=1),
        ):
            with self.subTest(fmt=fmt), self.assertRaises(InvalidRequest):
                endpoint.plan(chat_body(response_format=fmt), chat=True)
        for opts in (dict(guided_json=schema), dict(guided_regex="ok"), dict(guided_choice=["ok"]),
                     dict(stop="}"), dict(no_repeat_ngram_size=4)):
            with self.assertRaises(InvalidRequest):
                endpoint.plan(chat_body(response_format=structured(schema), max_completion_tokens=48, **opts),
                              chat=True)
        with self.assertRaises(InvalidRequest):
            endpoint.plan(body(echo=True, guided_json={"const": 1}))
        with self.assertRaisesRegex(InvalidRequest, "no tokenization"):
            endpoint.plan(body(guided_json=schema))

    def test_http_multibyte_exact_and_errors(self):
        with host() as server:
            expected = compact({"a": "😀"})
            schema = {"type": "object", "properties": {"a": {"const": "😀"}}, "required": ["a"]}
            req = chat_body(response_format=structured(schema), max_completion_tokens=len(expected.encode()),
                            stream=True, logprobs=True, stream_options={"include_usage": True})
            response, data = send(server, "/v1/chat/completions", req)
            self.assertEqual(response.status, 200)
            *chunks, tail = frames(data)
            text = "".join(chunk["choices"][0]["delta"].get("content", "") for chunk in chunks)
            self.assertEqual(text, expected)
            self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "length")
            self.assertEqual(tail["usage"]["completion_tokens"], len(expected.encode()))
            req["max_completion_tokens"] -= 1
            self.assertEqual(send(server, "/v1/chat/completions", req)[0].status, 400)
            self.assertEqual(send(server, "/v1/completions", body(guided_json={"type": "wrong"}))[0].status, 400)


if __name__ == "__main__":
    unittest.main()
