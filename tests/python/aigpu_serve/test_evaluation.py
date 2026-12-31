# SPDX-License-Identifier: Apache-2.0
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_serve import Decoder, InvalidRequest, ModelConfig, ResourceLimit
from aigpu_serve.evaluation import Evaluation, Evaluator, emit, input_rows
from aigpu_serve.scoring import perplexity
from aigpu_serve.tokenizer import ByteTokenizer
from model_fixture import arrays, base


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        config = ModelConfig.from_dict(base(vocab_size=259, max_position_embeddings=12))
        self.model = self.enterContext(Decoder.from_arrays(config, arrays(config)))
        self.codec = ByteTokenizer()
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_document(self):
        opts = Evaluation(top=2, example_tokens=3, stride=5, bos=True, chunk=3)
        scorer = Evaluator(self.model, codec=self.codec, options=opts)
        source = "a text with 2 cats🐈"
        report, examples = scorer.document(source)
        expected = perplexity(self.model, [self.codec.encode(source)], bos=1, stride=5, chunk=3)
        self.assertEqual(expected, report)
        self.assertEqual(len(examples), 3)
        self.assertEqual(examples[2]["position"], 3)
        self.assertEqual(len(examples[2]["alternatives"]), 2)
        self.assertEqual(report.count, len(source.encode()))
        self.assertEqual((report, examples), scorer.document(self.codec.encode(source)))

    def test_alternatives(self):
        data = dict(id="ex", prompt="Hi", choices=["A", "abc", "ef", "ABC"])
        scorer = Evaluator(self.model, codec=self.codec, options=Evaluation(length_penalty=.5))
        result = scorer.choices(data["prompt"], data["choices"])
        self.assertEqual(result["forwarded_tokens"], 7)
        self.assertEqual(result["prefix_tokens"], 2)
        self.assertEqual(result["winner"], result["choices"][0]["index"])
        for choice in result["choices"]:
            more = data["choices"][choice["index"]]
            oracle, _ = scorer.document("Hi" + more, prefix=2)
            self.assertAlmostEqual(choice["score"], oracle.total_logprob / math.sqrt(oracle.count), places=6)
        rows = [(1, data), (2, dict(data, answer=result["winner"])), (3, dict(id="s", document=[0, 3, 4]))]
        records = list(scorer.corpus(rows))
        self.assertTrue(records[1]["correct"])
        self.assertEqual(records[-1]["accuracy"], 1.)
        self.assertEqual(records[-1]["questions"], 2)
        self.assertEqual(records[-1]["tokens"], 2)
        self.assertEqual(records[-1]["labelled"], 1)

    def test_corpus_totals(self):
        docs = [[1, 5, 7], [1, 13, 9, 0, 81, 66, 9]]
        path = self.folder / "examples.jsonl"
        path.write_text("\n" + "\n".join(json.dumps(dict(document=d)) for d in docs))
        records = list(Evaluator(self.model).corpus(input_rows(path)))
        self.assertEqual(records[0]["line"], 2)
        self.assertEqual(records[1]["id"], "3")
        self.assertIsNone(records[2]["accuracy"])
        summary = perplexity(self.model, docs)
        self.assertEqual(records[2]["tokens"], summary.count)
        self.assertAlmostEqual(records[2]["perplexity"], summary.perplexity)
        self.assertEqual(len(list(input_rows(path, max_rows=1))), 1)

    def test_json(self):
        path = self.folder / "rows"
        path.write_bytes(b"{}\r\n  \r\n{}\n")
        self.assertEqual(list(input_rows(path, line_bytes=2)), [(1, {}), (3, {})])
        with self.assertRaises(ResourceLimit):
            list(input_rows(path, line_bytes=1))
        for raw in (b"\n  \n", b"[]", b'{"a":1,"a":2}', b'{"a":NaN}', b"{", b"\xff"):
            path.write_bytes(raw)
            with self.assertRaises(InvalidRequest):
                list(input_rows(path))
        output = io.StringIO()
        emit({"values": [float("inf"), float("-inf")]}, output=output)
        self.assertEqual(json.loads(output.getvalue())["values"], ["Infinity", "-Infinity"])
        with self.assertRaises(InvalidRequest):
            emit({"bad": float("nan")}, output=output)

    def test_invalid(self):
        scorer = Evaluator(self.model)
        for data in ({"document": "abc"}, {"document": [1]}, {"document": [1, 2], "prefix": 2},
                     {"document": [1, 2], "bad": 4}, {"unknown": True}, {"choices": []},
                     {"choices": [[1], [2]], "prompt": [1, 2], "answer": 2},
                     {"choices": [[-1]], "prompt": [1, 2]}):
            with self.assertRaises(InvalidRequest):
                list(scorer.corpus([(1, data)]))
        with self.assertRaises(InvalidRequest):
            Evaluation(example_tokens=65536, top=64)
        with self.assertRaises(ResourceLimit):
            Evaluator(self.model, options=Evaluation(cache_bytes=8)).document([1, 2, 3])
