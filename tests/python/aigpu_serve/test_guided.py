# SPDX-License-Identifier: Apache-2.0

from copy import deepcopy
from dataclasses import replace
from itertools import product
import random
import re
import unittest

import numpy as np

from aigpu_serve import Filters, InvalidRequest, Request, ResourceLimit, Sampler, Sampling
from aigpu_serve.guided import (CompileLimits, Vocabulary, characters, compile_guide,
                                either, literal, optional, repeat, separated, sequence)
from aigpu_serve.speculative import ModelDraft, Offer, verify
from aigpu_serve.tokenizer import ByteTokenizer


class Pieces(ByteTokenizer):
    """Small irregular vocabulary, including duplicate spellings and split characters."""

    def __init__(self, *entries):
        self.words = entries
        super().__init__(vocab=259 + len(entries))

    def contains(self, token):
        return token in self.control or 259 <= token < self.vocab

    def token_bytes(self, token):
        self.token_id(token)
        return self.words[token - 259] if token >= 259 else None


class Language(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.codec = ByteTokenizer()
        cls.vocab = Vocabulary(cls.codec)

    def compile(self, expr, maximum=32, minimum=0, **kwargs):
        options = Sampling(eos=(2,), max_tokens=maximum, min_tokens=minimum, **kwargs)
        return compile_guide(expr, self.vocab, options)

    def test_unicode_boundaries(self):
        scalar = self.compile(characters(exclude=True), maximum=4)
        for code in [0, 10, 0x7f, 128, 0x7ff, 0x800, 0xd7ff, 0xe000, 0xfffd,
                     0xffff, 0x10000, 0x10ffff]:
            self.assertTrue(scalar.accepts(self.codec.encode(chr(code))))
        for value in (b"", b"rr", b"\0\0", b"\xff", b"\x80", b"\xc2", b"\xc0\x80", b"\xed\xa0\x80",
                      b"\xe0\x80\x80", b"\xf0\x8f\xbf\xbf", b"\xf5\x80\x80\x80", b"\xf4\x90\x80\x80"):
            self.assertFalse(scalar.accepts((b + 3 for b in value)), value)

    def test_ranges_and_complement(self):
        intervals = [(0, 3), (2, 4), (16, 165), (165, 0x956), (0x900, 0x9ff),
                     (0xd7fa, 0xe005), (0xfe63, 0x10016), (0x1430c, 0xc903b)]
        normal = self.compile(characters(*intervals))
        negative = self.compile(characters(*reversed(intervals), exclude=True))
        rng = random.Random(81)
        points = [i for a, b in intervals for i in (a - 1, a, a + 1, b - 1, b, b + 1)]
        for code in [*points, *(rng.randrange(0x110000) for _ in range(2000))]:
            if code < 0 or 0xd800 <= code < 0xe000:
                continue
            valid = any(a <= code <= b for a, b in intervals)
            ids = self.codec.encode(chr(code))
            self.assertEqual(normal.accepts(ids), valid, hex(code))
            self.assertEqual(negative.accepts(ids), not valid, hex(code))

    def test_late_token_lookahead(self):
        opts = Sampling(max_tokens=3, eos=(2,))
        graph = compile_guide(repeat(either("a", "ß", "学", "🙈")), self.vocab, opts)
        sampler = Sampler([3], self.codec.vocab, opts, graph=graph)
        choices = sampler.processor.admissible()[0]
        self.assertIn(2, choices)
        self.assertNotIn(self.codec.encode("🙈")[0], choices)
        self.assertIn(self.codec.encode("学")[0], choices)
        sampler.processor.push(self.codec.encode("a")[0])
        self.assertNotIn(self.codec.encode("学")[0], sampler.processor.admissible()[0])
        lead, last = self.codec.encode("ß")
        sampler.processor.push(lead)
        self.assertEqual(sampler.processor.admissible()[0], {last})

    def test_alternative_loops_do_not_escape(self):
        e = either(sequence(repeat("x"), "b"), "az", repeat(optional("q"), 2, 5),
                   sequence("b", repeat(either("", "c"), 0, None)))
        graph = self.compile(e)
        for size in range(5):
            for word in map("".join, product("xabzcq", repeat=size)):
                want = re.fullmatch("x*b|az|q{0,5}|bc*", word) is not None
                self.assertEqual(graph.accepts(self.codec.encode(word)), want, word)

    def test_lists_and_repetition(self):
        item = sequence(characters(("a", "z")), optional("!"))
        for low, high in ((0, 0), (0, 1), (0, 3), (1, 1), (2, 4), (3, None)):
            graph = self.compile(separated(item, ", ", low, high))
            for count in range(8):
                value = ", ".join("x!" if i % 2 else "y" for i in range(count))
                self.assertEqual(graph.accepts(self.codec.encode(value)),
                                 count >= low and (high is None or count <= high))
                self.assertFalse(graph.accepts(self.codec.encode(value + ", ")))
                self.assertFalse(graph.accepts(self.codec.encode(", " + value)))
        self.assertTrue(self.compile(sequence()).accepts([]))

    def test_regularity_checks(self):
        for bad in (lambda: either(), lambda: either(1), lambda: literal("\ud800"),
                    lambda: sequence(None), lambda: characters(("z", "x")),
                    lambda: characters(("a",)), lambda: characters("ab"),
                    lambda: characters(0xd800), lambda: characters((0, 0x10ffff), exclude=True),
                    lambda: characters(exclude=0), lambda: repeat("a", 3, 1),
                    lambda: separated("x", " ", True, 2)):
            with self.assertRaises(InvalidRequest):
                bad()

    def test_disconnected_vocabulary(self):
        codec = Pieces(b"a", b"z", b"ax", b"by", b"b", b"\xef", b"", None)
        graph = compile_guide(either("ax", "a", "b?", "by", "🐰"), codec, Sampling(eos=(2,)))
        self.assertTrue(graph.accepts([259]))
        self.assertTrue(graph.accepts([261]))
        self.assertTrue(graph.accepts([262]))
        self.assertEqual(set(graph.rows[0]), {259, 261, 262})
        with self.assertRaisesRegex(InvalidRequest, "no tokenization"):
            compile_guide("aaax", codec, Sampling(eos=(2,), max_tokens=2))
        with self.assertRaisesRegex(InvalidRequest, "independent byte"):
            Vocabulary(Pieces(b"", None))

    def test_intersection_against_enumeration(self):
        words = (b"a", b"ab", b"b", b"aba", b"ab", b"\xce", b"\xb2", "β".encode(), b"a\xce", b"\xff")
        codec = Pieces(*words)
        vocab = Vocabulary(codec)
        options = Sampling(eos=(2,), max_tokens=4, blocked=(260,))
        graph = compile_guide(sequence(repeat(either("a", "ab", "β")), optional("b")), vocab, options)
        indices = range(len(words))
        for count in range(5):
            for path in product(indices, repeat=count):
                try:
                    value = b"".join(words[i] for i in path).decode()
                    valid = 1 not in path and re.fullmatch("(a|ab|β)*b?", value) is not None
                except UnicodeError:
                    valid = False
                self.assertEqual(graph.accepts([i + 259 for i in path]), valid, path)
        self.assertTrue(graph.accepts([263]))
        self.assertFalse(graph.accepts([260]))

    def test_exact_length_residue_classes(self):
        e = either(repeat("ab", 1), "e", "abcde")
        with self.assertRaisesRegex(InvalidRequest, "minimum token length"):
            self.compile(e, 3, 3)
        with self.assertRaisesRegex(InvalidRequest, "no tokenization"):
            self.compile("abc", 2)
        for minimum in range(7):
            for maximum in range(max(minimum, 1), 8):
                words = {"e", "abcde", "ab", "abab", "ababab"}
                valid = [w for w in words if minimum <= len(w) <= maximum]
                if not valid:
                    with self.assertRaises(InvalidRequest):
                        self.compile(e, maximum, minimum)
                    continue
                opts = Sampling(eos=(2,), max_tokens=maximum, min_tokens=minimum)
                graph = compile_guide(e, self.vocab, opts)
                for word in words:
                    self.assertEqual(graph.accepts(self.codec.encode(word)), word in valid)
                for word in valid:
                    node = graph.start
                    for n in range(min(len(word) + 1, maximum)):
                        expected = {2 if len(v) == n else self.codec.encode(v[n])[0]
                                    for v in valid if v.startswith(word[:n])}
                        self.assertEqual(set(graph.allowed_at(node, opts, n)), expected,
                                         (minimum, maximum, n, word))
                        if n < len(word):
                            node = graph.advance(node, self.codec.encode(word[n])[0])

    def test_limit_expansion(self):
        def attempt(expr, **settings):
            limits = CompileLimits(**settings)
            with self.subTest(settings=settings), self.assertRaises(ResourceLimit):
                options = Sampling(eos=(2,), min_tokens=1, max_tokens=32)
                compile_guide(expr, self.codec, options, limits=limits)
        attempt("abc", vocab=200)
        attempt("xyz", vocab_bytes=255)
        attempt("a" * 30, work=5)
        attempt(repeat(repeat("a", 3), 1), expression_depth=2)
        attempt(repeat("aa", 12), nfa_states=10)
        attempt(repeat("a", 3), nfa_arcs=1)
        attempt("ab", byte_states=1)
        attempt("abc", byte_arcs=1)
        attempt("abc", subset_items=1)
        attempt("abc", token_states=1)
        attempt("abc", token_arcs=1)
        attempt("abc", viability_items=1)
        with self.assertRaises(InvalidRequest):
            CompileLimits(token_states=100000)
        with self.assertRaises(ResourceLimit):
            compile_guide("a", self.vocab, Sampling(eos=(2,)), limits=CompileLimits(vocab_bytes=10))

    def test_long_required_prefix(self):
        pattern = "abc" * 1000
        graph = self.compile(pattern, len(pattern))
        self.assertEqual(graph.stats.byte_arcs, len(pattern))
        self.assertEqual(graph.stats.token_states, len(pattern) + 1)
        self.assertTrue(graph.accepts(self.codec.encode(pattern)))

    def test_hard_constraints(self):
        opts = Sampling(eos=(2,), max_tokens=4)
        for change in (dict(eos=()), dict(eos=(0,), blocked=(0,)), dict(allowed=(100,)),
                       dict(stop=((100,),)), dict(forbidden=((100,),)), dict(no_repeat_ngram=2)):
            with self.assertRaises(InvalidRequest):
                compile_guide("aa", self.codec, replace(opts, **change))
        chosen = replace(opts, allowed=(2, 100))
        graph = compile_guide(either("aa", "bb"), self.codec, chosen)
        self.assertTrue(graph.accepts([100, 100]))
        self.assertFalse(graph.accepts([101, 101]))
        for alt in (opts, replace(chosen, min_tokens=1), replace(chosen, blocked=(3,)),
                    replace(chosen, max_tokens=5)):
            with self.assertRaisesRegex(InvalidRequest, "differ"):
                Request("x", (55,), alt, grammar=graph).validate(259, 32)
            with self.assertRaisesRegex(InvalidRequest, "differ"):
                Sampler([], 259, alt, graph=graph)
        clone = replace(chosen, seed=372, bias=((100, -2),))
        Request("x", (55,), clone, grammar=graph).validate(259, 32)
        subset = replace(chosen, eos=(0, 2))
        guide = compile_guide(optional("a"), self.vocab, subset)
        self.assertEqual(set(guide.allowed_at(guide.start, subset, 0)), {2, 100})

    def test_sampling_rollback_and_speculation(self):
        options = Sampling(max_tokens=8, min_tokens=4, filters=Filters(temperature=0), eos=(2,))
        expr = sequence("π", repeat(either("x", "學", "!"), 2), "z")
        graph = compile_guide(expr, self.vocab, options)
        sampler = Sampler([44], 259, options, graph=graph)
        duplicate = deepcopy(graph)
        self.assertIsNot(duplicate, graph)
        with self.assertRaises(TypeError):
            duplicate.rows[0][1] = 0
        duplicate.start = 19
        self.assertEqual(graph.start, 0)
        rng = np.random.default_rng(844)
        logits = rng.standard_normal((9, 259)).astype(np.float32)
        ordinary = sampler.clone()
        while not ordinary.done:
            ordinary.next(logits[ordinary.generated])
        self.assertRegex(self.codec.decode(ordinary.visible), "^π[x學!]{2,}z$")
        self.assertTrue(graph.accepts(ordinary.visible))
        marker = sampler.bookmark()
        self.assertTrue(verify(sampler, (Offer(2),), logits[:2]).rejected)
        self.assertEqual(sampler.visible, ordinary.visible[:1])
        sampler.restore(marker)
        draft = ModelDraft(lambda seq: logits[len(seq) - 1])
        offers = draft.propose(sampler, 8)
        result = verify(sampler, offers, logits[:len(offers) + 1])
        self.assertFalse(result.rejected)
        self.assertTrue(sampler.done)
        self.assertEqual(sampler.visible, ordinary.visible)
        sampler.audit()


if __name__ == "__main__":
    unittest.main()
