# SPDX-License-Identifier: Apache-2.0
"""Compare constrained sampling with the independent jsonschema validator."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
import json
import random

from jsonschema import Draft202012Validator
import numpy as np

from aigpu_serve import Sampling, Sampler
from aigpu_serve.guided import GuideCache
from aigpu_serve.tokenizer import ByteTokenizer


def inventory():
    sensor = {
        "type": "object",
        "properties": {
            "station": {"enum": ["α", "north", "😀"]},
            "reading": {"type": ["number", "null"]},
            "quality": {"type": "integer", "minimum": -7, "maximum": 302},
        },
        "additionalProperties": False,
        "required": ["station", "quality"],
    }
    yield sensor
    yield {"type": "array", "items": sensor, "minItems": 1, "maxItems": 2}
    yield {"type": "object", "properties": {
        "a": {"type": "string", "minLength": 1, "maxLength": 4},
        "b": {"type": "array", "items": {"type": "integer", "minimum": -30, "maximum": 10}},
        "c": {"type": "null"}, "d": {"type": "boolean"}}, "additionalProperties": False}
    yield {
        "$defs": {"kind": {"type": "string", "enum": ["small", "large"]}},
        "anyOf": [{"$ref": "#/$defs/kind"}, {"type": "array", "items": {"$ref": "#/$defs/kind"}}]
    }
    yield {"type": "integer"}
    yield {"type": "number"}
    yield {"type": "string", "minLength": 2, "maxLength": 8}
    yield {"type": "array", "items": {"type": "string", "maxLength": 2}, "maxItems": 4}
    rng = random.Random(103)
    for _ in range(16):
        a, b = sorted(rng.sample(range(-200000, 200000), 2))
        yield {"type": "integer", "minimum": a, "exclusiveMaximum": b}


def unique(pairs):
    if len({name for name, _ in pairs}) != len(pairs):
        raise AssertionError("duplicate JSON property")
    return dict(pairs)


def main():
    rng = np.random.default_rng(0xBB11)
    codec = ByteTokenizer()
    cache = GuideCache(codec)
    total = 0
    histogram = Counter()
    distinct = set()
    schemas = list(inventory())
    for index, schema in enumerate(schemas):
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        options = Sampling(eos=codec.eos, max_tokens=80, seed=index)
        graph = cache.json(schema, options)
        # Include a budget that forces termination at the shortest
        # representation, plus longer calls where EOS can be sampled.
        short = replace(options, max_tokens=graph.stats.minimum_length)
        tight = cache.json(schema, short)
        for trial in range(32):
            selected, law = (tight, short) if trial == 0 else (graph, options)
            sampler = Sampler([3], codec.vocab, law, graph=selected)
            while not sampler.done:
                sampler.next(rng.standard_normal(codec.vocab))
            raw = b"".join(codec.token_bytes(t) for t in sampler.visible)
            source = raw.decode("utf-8")
            if not selected.accepts(sampler.visible) or codec.decode(sampler.visible) != source:
                raise AssertionError("terminal path and decoder disagree")
            value = json.loads(source, object_pairs_hook=unique)
            validator.validate(value)
            distinct.add(source)
            histogram[sampler.finish] += 1
            total += 1
    if total != 768 or histogram["length"] < len(schemas) or not histogram["stop"]:
        raise AssertionError(("missing end conditions", total, histogram))
    print(total, "outputs validated against", len(schemas), "schemas")
    print(len(distinct), "distinct strings", dict(histogram))


if __name__ == "__main__":
    main()
