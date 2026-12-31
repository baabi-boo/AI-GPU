# SPDX-License-Identifier: Apache-2.0
import itertools
import unittest

from aigpu_serve import Choice, InvalidModel, InvalidRequest, ResourceLimit, StateError
from aigpu_serve.chat import ChatTemplate, Message, messages
from aigpu_serve.distribution import Alternative
from aigpu_serve.stream_text import TextStream, stop_strings
from aigpu_serve.tokenizer import ByteTokenizer, Tokenizer, text


def scored(ids):
    return [Choice(i, -.25, (Alternative(i, -.25), Alternative(35, -1.5))) for i in ids]


class TextTests(unittest.TestCase):
    def setUp(self):
        self.codec = ByteTokenizer()

    def test_roundtrip(self):
        for source in ["", "\0", "🪶狸", "a\tאe\u0301", "b\n c", "Ω"]:
            ids = self.codec.encode(source, bos=True) + (2,)
            self.assertEqual(self.codec.decode(ids), source)
            self.assertEqual(self.codec.decode(ids, skip_special=False), "<1>" + source + "<2>")
            dec = self.codec.decoder()
            pieces = [dec.push(t) for t in ids] + [dec.finish()]
            self.assertEqual("".join(pieces), source)
            with self.assertRaises(StateError):
                dec.finish()

    def test_incomplete_utf8(self):
        ids = self.codec.encode("A🌙")[:-1]
        dec = self.codec.decoder()
        self.assertEqual("".join(dec.push(i) for i in ids), "A")
        self.assertEqual(dec.finish(), "\ufffd")
        self.assertEqual(self.codec.decode(ids), "A\ufffd")
        delta = TextStream(self.codec, logprobs=True).push(scored(ids), final=True)
        self.assertEqual(len(delta.scores), 4)
        self.assertEqual(delta.text, "A\ufffd")

    def test_limits(self):
        for value in (b"hello", "\ud800", "", 12):
            with self.assertRaises(InvalidRequest):
                text(value, "test")
        with self.assertRaises(InvalidRequest):
            self.codec.encode("a", limit=1, bos=True)
        with self.assertRaises(InvalidRequest):
            self.codec.encode("🪶", limit=3)
        with self.assertRaises(InvalidRequest):
            self.codec.token_id(259)
        with self.assertRaises(InvalidModel):
            ByteTokenizer(offset=1)
        with self.assertRaises(InvalidRequest):
            ByteTokenizer(vocab=260).check_prompt([259], limit=20)
        with self.assertRaises(ResourceLimit):
            TextStream(self.codec, max_bytes=1).push(scored(self.codec.encode("ab")))
        with self.assertRaises(ResourceLimit):
            TextStream(self.codec, max_tokens=2).push(scored(self.codec.encode("abc")))
        with self.assertRaises(ResourceLimit):
            TextStream(self.codec, logprobs=True, max_scores=2).push(scored([4]))
        self.assertEqual(ByteTokenizer(vocab=260).undefined, (259,))
        self.assertEqual(self.codec.describe()["special"], 3)

    def test_invalid_sequence_followed_by_visible_token(self):
        for raw in (b"\xc2A", b"\xe1\x84A", b"\xf1\x80\x80A"):
            for stop in (None, "A"):
                seq = scored([i + self.codec.offset for i in raw])
                stream = TextStream(self.codec, stops=stop, logprobs=True)
                out = stream.push(seq, final=True)
                self.assertEqual(out.text, "\ufffd" + ("" if stop else "A"))
                self.assertEqual([x.offset for x in out.scores],
                                 [0] * (len(raw) - 1) + ([] if stop else [1]))
                self.assertEqual(b"".join(x.payload for x in out.scores), raw[:-1] if stop else raw)

    def test_invalid_lead_before_split_character(self):
        for value in ("é", "猫", "🌛"):
            for stop in (None, value):
                payload = b"\xc2" + value.encode()
                stream = TextStream(self.codec, stops=stop, logprobs=True)
                choices = scored([b + self.codec.offset for b in payload])
                first = stream.push(choices[:2])
                self.assertEqual(first.text, "\ufffd")
                self.assertEqual([item.payload for item in first.scores], [b"\xc2"])
                rest = stream.push(choices[2:], final=True)
                self.assertEqual(rest.text, "" if stop else value)
                expected = b"" if stop else value.encode()
                self.assertEqual(b"".join(item.payload for item in rest.scores), expected)
                self.assertEqual([item.offset for item in rest.scores], [1] * len(expected))

    def test_stops(self):
        cases = [
            ("first🌲second", ["🌲s"], "first", "🌲s"),
            ("AABABCD", ["ABA", "ABC"], "A", "ABA"),
            ("AABABCD", ["BA", "ABA"], "A", "ABA"),
            ("a b c d", [" ", "c"], "a", " "),
            ("partial", ["tials", "x"], "partial", None),
            ("abc", ["abc"], "", "abc"),
            ("🚴🏼👩", ["🏼"], "🚴", "🏼"),
            ("🍎eat", ["e", "ate"], "🍎", "e"),
        ]
        for source, stops, expected, matched in cases:
            seq = scored(self.codec.encode(source))
            for cut in range(1, len(seq) + 1):
                stream = TextStream(self.codec, stops=stops, logprobs=True)
                parts, raw = [], bytearray()
                for offset in range(0, len(seq), cut):
                    event = stream.push(seq[offset:offset+cut], final=offset+cut >= len(seq))
                    parts.append(event.text)
                    for score in event.scores:
                        raw.extend(score.payload)
                    self.assertTrue(expected.startswith("".join(parts)))
                    if event.stop:
                        break
                self.assertTrue(stream.closed)
                self.assertEqual(stream.stop, matched)
                self.assertEqual("".join(parts), expected)
                self.assertEqual(bytes(raw), expected.encode())
                self.assertEqual(stream.characters, len(expected))
                with self.assertRaises(StateError):
                    stream.finish()

    def test_all_small_prefixes(self):
        for length in range(7):
            for symbols in itertools.product("ab", repeat=length):
                source = "".join(symbols)
                stops = ("abba", "ba", "aab")
                match = None
                visible = source
                for end in range(1, len(source) + 1):
                    candidates = [s for s in stops if source[:end].endswith(s)]
                    if candidates:
                        match = max(candidates, key=len)
                        visible = source[:end-len(match)]
                        break
                stream = TextStream(self.codec, stops=stops)
                out = ""
                for item in scored(self.codec.encode(source)):
                    out += stream.push([item]).text
                    if stream.closed:
                        break
                if not stream.closed:
                    out += stream.finish().text
                self.assertEqual((out, stream.stop), (visible, match))

    def test_logs(self):
        seq = scored(self.codec.encode("猫*A"))
        value = TextStream(self.codec, logprobs=True).push(seq, final=True)
        self.assertEqual(value.legacy_scores(self.codec, base=2)["text_offset"], [2, 2, 2, 3, 4])
        chats = value.chat_scores(self.codec)["content"]
        self.assertEqual(b"".join(bytes(item["bytes"]) for item in chats), "猫*A".encode())
        self.assertEqual(chats[-1]["top_logprobs"][1]["token"], " ")
        self.assertEqual(len(value.legacy_scores(self.codec)["top_logprobs"]), 5)

    def test_invalid_stops(self):
        self.assertEqual(stop_strings("end"), ("end",))
        self.assertEqual(stop_strings(["a", "b", "a"]), ("a", "b"))
        for value in ([], {}, [""], 0, ["🌙" * 129], ["abc"] * 17):
            with self.assertRaises(InvalidRequest):
                stop_strings(value)


class ChatTests(unittest.TestCase):
    def test_messages(self):
        turns = [{"role": "user", "content": [{"type": "text", "text": "hi"},
                                             {"type": "text", "text": "!"}]}]
        self.assertEqual(messages(turns), (Message("user", "hi!"),))
        codec = ByteTokenizer()
        template = ChatTemplate(codec, "plain", system="Be brief.")
        prompt = template.encode(turns, limit=200)
        self.assertEqual(codec.decode(prompt.ids), "system: Be brief.\nuser: hi!\nassistant: ")
        self.assertEqual(prompt.turns, 2)
        explicit = [{"role": "system", "content": "specific"}] + turns
        prompt = template.encode(explicit, limit=200)
        self.assertEqual(codec.decode(prompt.ids), "system: specific\nuser: hi!\nassistant: ")
        self.assertEqual(prompt.eos, (2,))

    def test_roles(self):
        user = Message("user", "hi")
        bot = Message("assistant", "yes")
        for invalid in (None, [], [bot], [user, user], [user, bot],
                        [user, {"role": "system", "content": ""}],
                        [{"role": "user", "content": [{"type": "image"}]}],
                        [{"role": "user", "content": "ok", "tools": {}}],
                        [{"role": "tool", "content": "a"}]):
            with self.assertRaises(InvalidRequest):
                messages(invalid)
        with self.assertRaises(InvalidRequest):
            messages([user, bot, user], limit=4)
        with self.assertRaises(InvalidRequest):
            messages([user, bot, user], max_messages=1)
        with self.assertRaises(InvalidModel):
            ChatTemplate(ByteTokenizer(), "llama3")
        with self.assertRaises(InvalidModel):
            ChatTemplate(ByteTokenizer(), "unknown")
