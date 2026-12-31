# SPDX-License-Identifier: Apache-2.0
"""Optional test with tokenizers. Generates local BPE and WordLevel JSON."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers

from aigpu_serve import Choice, InvalidModel, InvalidRequest
from aigpu_serve import Sampling
from aigpu_serve.chat import ChatTemplate, Message
from aigpu_serve.guided import Vocabulary, compile_guide, either, repeat, sequence
from aigpu_serve.stream_text import TextStream
from aigpu_serve.tokenizer import FastTokenizer


class Reference(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = TemporaryDirectory()
        cls.addClassCleanup(cls.dir.cleanup)
        cls.root = Path(cls.dir.name)
        token = Tokenizer(models.BPE())
        token.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
        token.decoder = decoders.ByteLevel()
        special = ["<s>", "</s>", "<|im_start|>", "<|im_end|>", "<|eot_id|>",
                   "<|start_header_id|>", "<|end_header_id|>", "<｜User｜>", "<｜Assistant｜>",
                   "<｜end▁of▁sentence｜>"]
        trainer = trainers.BpeTrainer(show_progress=False, vocab_size=330,
                                      initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
                                      special_tokens=special)
        token.train_from_iterator(["apple apple apple banana", "user\n Message", "你好，世界!", "か"], trainer)
        token.enable_padding(length=80)
        token.enable_truncation(max_length=2)
        token.save(str(cls.root / "tokenizer.json"))
        token.no_padding()
        token.no_truncation()
        cls.actual = token
        cls.codec = FastTokenizer.open(cls.root, vocab=340, bos=0, eos=(1,))

    def test_compare(self):
        for word in ("א🙈", "a a *b*", "apple\0hello", "a<|im_end|>b",
                     "か は", "👨‍💻 \t", "你好，世界!"):
            ids = self.codec.encode(word)
            self.assertEqual(list(ids), self.actual.encode(word).ids)
            self.assertEqual(b"".join(self.codec.token_bytes(i) for i in ids), word.encode())
            self.assertEqual(self.codec.decode(ids), self.actual.decode(list(ids)))
            stream = self.codec.decoder()
            decoded = "".join(stream.push(i) for i in ids) + stream.finish()
            self.assertEqual(decoded, self.actual.decode(list(ids)))
        with self.assertRaises(InvalidRequest):
            self.codec.token_id(339)
        self.assertIn(339, self.codec.undefined)

    def test_guided_byte_level(self):
        codec = self.codec
        vocab = Vocabulary(codec)
        language = sequence(either("🙈", "か"), repeat("apple", 1, 2), "!")
        opts = Sampling(eos=(1,), max_tokens=14)
        graph = compile_guide(language, vocab, opts)
        singles = {codec.token_bytes(i): i for i in vocab.ids if len(codec.token_bytes(i)) == 1}
        for word in ("🙈apple!", "かapple!", "かappleapple!"):
            ids = codec.encode(word)
            self.assertTrue(graph.accepts(ids))
            split = tuple(singles[bytes([b])] for b in word.encode())
            self.assertTrue(graph.accepts(split))
            self.assertEqual(codec.decode(split), word)
        one = compile_guide("apple", vocab, Sampling(eos=(1,), max_tokens=1))
        self.assertEqual(one.allowed(0), codec.encode("apple"))

    def test_added_token_bytes(self):
        token = Tokenizer.from_str(self.actual.to_str())
        token.add_tokens(["Ġtest", "étest", "中", "\nraw", "<B>"])
        codec = FastTokenizer(token, vocab=token.get_vocab_size(), bos=0, eos=(1,), byte_level=True)
        for word in ("Ġtest", "étest", "中", "\nraw", "<B>"):
            i = token.token_to_id(word)
            self.assertEqual(codec.token_bytes(i).decode("utf-8", errors="replace"), token.decode([i]))
        graph = compile_guide(" test", codec, Sampling(eos=(1,), max_tokens=1))
        self.assertTrue(graph.accepts([token.token_to_id("Ġtest")]))
        middle = token.token_to_id("étest")
        self.assertFalse(graph.accepts([middle]))

    def test_split_and_flush(self):
        ids = self.codec.encode("🥐")[:-1]
        stream = self.codec.decoder()
        self.assertEqual(["" for _ in ids], [stream.push(i) for i in ids])
        self.assertEqual(stream.finish(), "\ufffd")
        self.assertEqual(len(self.codec.encode("apple")), 1)
        choices = [Choice(t, -.2) for t in self.codec.encode("apple")]
        out = TextStream(self.codec, stops="ple", logprobs=True).push(choices, final=True)
        self.assertEqual((out.text, out.stop, out.scores), ("ap", "ple", ()))

    def test_invalid_prefix(self):
        lookup = {self.codec.token_bytes(i): i for i in range(self.codec.vocab)
                  if self.codec.contains(i)}
        for marker in ("A", "é", "🌛"):
            raw = b"\xc2" + marker.encode()
            ids = [lookup[bytes([b])] for b in raw]
            choices = [Choice(item, -.2) for item in ids]
            stream = TextStream(self.codec, stops=marker, logprobs=True)
            out = stream.push(choices, final=True)
            self.assertEqual(out.text, "\ufffd")
            self.assertEqual([item.payload for item in out.scores], [b"\xc2"])

    def test_chat(self):
        turns = [Message("system", "guide"), Message("user", "ha"),
                 Message("assistant", "yes"), Message("user", "again")]
        for name, terminal in (("chatml", 3), ("llama3", 4), ("deepseek", 9)):
            template = ChatTemplate(self.codec, name)
            result = template.encode(turns, limit=200)
            self.assertIn(terminal, result.eos)
            text = self.codec.decode(result.ids, skip_special=False)
            self.assertEqual(text.startswith("<s>"), name != "chatml")
            if name == "chatml":
                self.assertTrue(text.endswith("<|im_start|>assistant\n"))
                self.assertEqual(text.count("<|im_end|>"), 4)
            elif name == "llama3":
                self.assertTrue(text.endswith("<|start_header_id|>assistant<|end_header_id|>\n\n"))
            else:
                self.assertEqual(text, "<s>guide<｜User｜>ha<｜Assistant｜>yes<｜end▁of▁sentence｜>"
                                       "<｜User｜>again<｜Assistant｜>")
            for content in ("hi</s>", "bad" + next(iter(template.markers))):
                with self.assertRaises(InvalidRequest):
                    template.encode([Message("user", content)], limit=80)

    def test_nonbyte(self):
        path = self.root / "word.json"
        token = Tokenizer(models.WordLevel({"word": 0, "other": 1, "<u>": 2}, unk_token="<u>"))
        token.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
        token.save(str(path))
        codec = FastTokenizer.open(path, vocab=3)
        self.assertEqual(codec.encode("word other"), (0, 1))
        self.assertIsNone(codec.token_bytes(1))
        stream = codec.decoder()
        self.assertEqual([stream.push(i) for i in (1, 0, 1)], ["other", " word", " other"])
        self.assertEqual(stream.finish(), "")

    def test_invalid_files(self):
        with self.assertRaises(InvalidModel):
            FastTokenizer.open(self.root, vocab=32)
        with self.assertRaises(InvalidModel):
            FastTokenizer.open(self.root, vocab=340, size_limit=12)
        with self.assertRaises(InvalidModel):
            FastTokenizer.open(self.root, vocab=340, eos=(339,))
        path = self.root / "invalid.json"
        path.write_text('{"unknown": true}')
        with self.assertRaises(InvalidModel):
            FastTokenizer.open(path, vocab=1)


if __name__ == "__main__":
    unittest.main()
