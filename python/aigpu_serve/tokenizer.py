# SPDX-License-Identifier: Apache-2.0
"""Local tokenization and incremental UTF-8 for decoder-only language models."""

from __future__ import annotations

from abc import ABC, abstractmethod
import codecs
from pathlib import Path

from .config import read_object
from .errors import (InvalidModel, InvalidRequest, ResourceLimit, boolean, check,
                     integer, state, tokens)


def text(value, name, *, maximum=1 << 20, empty=False):
    check(isinstance(value, str) and (empty or value), f"expected text for {name}")
    check(len(value) <= maximum, f"{name} too long")
    try:
        count = len(value.encode("utf-8"))
    except UnicodeError as exc:
        raise InvalidRequest(f"{name} must be valid Unicode") from exc
    check(count <= maximum, f"{name} exceeds {maximum} UTF-8 bytes")
    return value


class TextDecoder(ABC):
    """Append-only decode. finish() flushes a possible incomplete character."""

    def __init__(self, codec, max_tokens, max_bytes):
        self.codec = codec
        self.max_tokens = integer(max_tokens, "decode limit", 1, 1 << 24)
        self.max_bytes = integer(max_bytes, "output byte limit", 1, 1 << 31)
        self.count = self.written = 0
        self.closed = False

    @abstractmethod
    def _push(self, token):
        ...

    @abstractmethod
    def _flush(self):
        ...

    @property
    def pending_tokens(self):
        """Trailing tokens fully buffered even after a nonempty push result."""
        return 0

    def _publish(self, part):
        self.written += len(part.encode("utf-8"))
        if self.written > self.max_bytes:
            self.closed = True
            raise ResourceLimit("decoded text too large")
        return part

    def push(self, token):
        state(not self.closed, "decoder already finalized")
        check(self.count < self.max_tokens, "too many decoded tokens", ResourceLimit)
        token = self.codec.token_id(token)
        self.count += 1
        return self._publish(self._push(token))

    def finish(self):
        state(not self.closed, "decoder already finalized")
        self.closed = True
        return self._publish(self._flush())


class Tokenizer(ABC):
    """A read-only mapping shared across requests with per-request decoders."""

    def __init__(self, vocab, *, special=(), bos=None, eos=()):
        self.vocab = integer(vocab, "model vocabulary", 1, 1 << 31)
        self.bos = integer(bos, "BOS", 0, self.vocab - 1) if bos is not None else None
        self.eos = tokens(eos, self.vocab, limit=256, name="EOS", empty=True)
        self.special = frozenset(tokens(special, self.vocab, limit=1 << 20, name="special", empty=True))
        self.control = self.special | set(self.eos)
        if self.bos is not None:
            self.control |= {self.bos}

    @abstractmethod
    def contains(self, token):
        ...

    @abstractmethod
    def encode(self, value, *, limit=1 << 20, bos=False):
        ...

    @abstractmethod
    def decode(self, ids, *, skip_special=True):
        ...

    @abstractmethod
    def decoder(self, *, max_tokens=1 << 20, max_bytes=1 << 24):
        ...

    def token_id(self, value):
        value = integer(value, "token", 0, self.vocab - 1)
        check(self.contains(value), f"token {value} is undefined for the tokenizer")
        return value

    def check_prompt(self, ids, *, limit):
        result = tokens(ids, self.vocab, limit=limit, name="prompt")
        check(all(self.contains(i) for i in result), "prompt has undefined token IDs")
        return result

    def _encoded(self, ids, limit, bos):
        count = integer(limit, "encode limit", 1, 1 << 24)
        if boolean(bos, "prepend BOS"):
            check(self.bos is not None, "tokenizer has no BOS")
            ids = (self.bos, *ids)
        check(len(ids) <= count, "encoded text exceeds context")
        return tuple(ids)

    def marker(self, value):
        ids = self.encode(value, limit=256)
        return ids[0] if len(ids) == 1 and ids[0] in self.control else None

    def token_bytes(self, token):
        """Return exact bytes if they are context independent, else None."""
        self.token_id(token)
        return None

    def token_text(self, token):
        return self.decode((token,), skip_special=False)

    @property
    def undefined(self):
        return ()

    def describe(self):
        return {"vocab": self.vocab, "special": len(self.control), "bos": self.bos,
                "eos": list(self.eos), "undefined": len(self.undefined)}


class _ByteStream(TextDecoder):
    def __init__(self, codec, max_tokens, max_bytes):
        super().__init__(codec, max_tokens, max_bytes)
        self._decode = codecs.getincrementaldecoder("utf-8")("replace")

    def _push(self, token):
        if token in self.codec.control:
            return ""
        return self._decode.decode(self.codec.token_bytes(token))

    def _flush(self):
        return self._decode.decode(b"", final=True)

    @property
    def pending_tokens(self):
        # This codec represents each byte as its own token. A new lead
        # byte can end an invalid sequence and start another character.
        return len(self._decode.getstate()[0])


class ByteTokenizer(Tokenizer):
    """One token per UTF-8 byte with contiguous IDs and explicit control tokens."""

    def __init__(self, vocab=259, *, offset=3, special=(0,), bos=1, eos=(2,)):
        super().__init__(vocab, special=special, bos=bos, eos=eos)
        self.offset = integer(offset, "byte offset", 0, self.vocab - 256)
        check(all(not self._byte(token) for token in self.control),
              "byte alphabet overlaps control tokens", InvalidModel)
        check(self.vocab <= 1 << 20, "byte vocabulary too large", InvalidModel)
        self._missing = tuple(i for i in range(self.vocab) if not self.contains(i))

    def _byte(self, token):
        return self.offset <= token < self.offset + 256

    def contains(self, token):
        return self._byte(token) or token in self.control

    def token_bytes(self, token):
        self.token_id(token)
        if self._byte(token):
            return bytes([token - self.offset])
        return None

    def encode(self, value, *, limit=1 << 20, bos=False):
        value = text(value, "prompt", maximum=1 << 24, empty=True)
        raw = value.encode()
        check(len(raw) <= integer(limit, "encode limit", 1), "encoded text exceeds context")
        return self._encoded(tuple(self.offset + b for b in raw), limit, bos)

    def decode(self, ids, *, skip_special=True):
        boolean(skip_special, "skip special tokens")
        raw = bytearray()
        for value in tokens(ids, self.vocab, limit=1 << 24, empty=True):
            token = self.token_id(value)
            if self._byte(token):
                raw.append(token - self.offset)
            elif not skip_special:
                raw.extend(f"<{token}>".encode("ascii"))
        return raw.decode("utf-8", "replace")

    def decoder(self, *, max_tokens=1 << 20, max_bytes=1 << 24):
        return _ByteStream(self, max_tokens, max_bytes)

    @property
    def undefined(self):
        return self._missing


def _byte_alphabet():
    """Invert the tokenizer ByteLevel remapping of non-printable bytes."""
    result = {}
    private = iter(range(256, 512))
    for byte in range(256):
        code = byte if 33 <= byte <= 126 or 161 <= byte <= 172 or byte >= 174 else next(private)
        result[chr(code)] = byte
    return result


class _FastStream(TextDecoder):
    def __init__(self, codec, max_tokens, max_bytes):
        super().__init__(codec, max_tokens, max_bytes)
        from tokenizers.decoders import DecodeStream
        self._decoder = DecodeStream(skip_special_tokens=True)
        self._tokens = []
        self._sent = []

    def _push(self, token):
        if token in self.codec.control:
            return ""
        self._tokens.append(token)
        try:
            part = self._decoder.step(self.codec._impl, token)
        except Exception as exc:
            raise InvalidModel("incremental detokenization failed") from exc
        if part:
            self._sent.append(part)
        return part or ""

    def _flush(self):
        # DecodeStream withholds bytes for an incomplete final code point.
        actual = self.codec.decode(self._tokens)
        sent = "".join(self._sent)
        check(actual.startswith(sent), "tokenizer rewrote previously sent content", InvalidModel)
        return actual[len(sent):]


class FastTokenizer(Tokenizer):
    """Hugging Face tokenizers JSON only. No remote files or Python model code."""

    def __init__(self, impl, *, vocab, bos=None, eos=(), special=(), byte_level=False):
        added = impl.get_added_tokens_decoder()
        marked = {key for key, item in added.items() if item.special}
        super().__init__(vocab, special=marked | set(special), bos=bos, eos=eos)
        self._impl = impl
        self._byte_map = _byte_alphabet() if byte_level else None
        check(self.vocab <= (1 << 21), "model vocabulary too large for tokenizer", InvalidModel)
        table = impl.get_vocab(with_added_tokens=True)
        check(table and max(table.values()) < self.vocab, "tokenizer and model vocabularies disagree",
              InvalidModel)
        known = set(table.values())
        check(self.control <= known, "model control token missing from tokenizer", InvalidModel)
        self._defined = frozenset(known)
        self._missing = tuple(i for i in range(self.vocab) if i not in known)

    @classmethod
    def open(cls, path, *, vocab, bos=None, eos=(), special=(), size_limit=128 << 20):
        try:
            from tokenizers import Tokenizer as Backend
            from tokenizers.decoders import DecodeStream  # noqa: F401
        except ImportError as exc:
            raise InvalidModel("install tokenizers with DecodeStream support") from exc
        path = Path(path)
        if path.is_dir():
            path = path / "tokenizer.json"
        # Check the file size and parse a single snapshot. No post-processor
        # may silently truncate or pad a valid request before accounting.
        spec = read_object(path, limit=size_limit)
        import json
        try:
            impl = Backend.from_str(json.dumps(spec, ensure_ascii=False, allow_nan=False))
            impl.no_padding()
            impl.no_truncation()
        except Exception as exc:
            raise InvalidModel("invalid tokenizer.json") from exc
        decoder = spec.get("decoder") or {}
        byte_level = isinstance(decoder, dict) and decoder.get("type") == "ByteLevel"
        return cls(impl, vocab=vocab, bos=bos, eos=eos, special=special, byte_level=byte_level)

    @classmethod
    def for_model(cls, path, config):
        other = () if config.pad is None else (config.pad,)
        return cls.open(path, vocab=config.vocab, bos=config.bos, eos=config.eos, special=other)

    def contains(self, token):
        return token in self._defined

    def encode(self, value, *, limit=1 << 20, bos=False):
        value = text(value, "prompt", maximum=1 << 24, empty=True)
        try:
            encoded = self._impl.encode(value, add_special_tokens=False)
        except Exception as exc:
            raise InvalidRequest("prompt cannot be tokenized") from exc
        return self._encoded(encoded.ids, limit, bos)

    def decode(self, ids, *, skip_special=True):
        skip = boolean(skip_special, "skip special tokens")
        items = tokens(ids, self.vocab, limit=1 << 24, empty=True)
        check(all(self.contains(i) for i in items), "cannot decode undefined tokens")
        if skip:
            items = tuple(i for i in items if i not in self.control)
        try:
            return self._impl.decode(list(items), skip_special_tokens=skip)
        except Exception as exc:
            raise InvalidModel("token decoding failed") from exc

    def token_bytes(self, token):
        self.token_id(token)
        if self._byte_map is None:
            return None
        piece = self._impl.id_to_token(token)
        try:
            return bytes(self._byte_map[c] for c in piece)
        except KeyError:
            # ByteLevel attempts the inverse mapping for the entire
            # token, including added tokens. It falls back to literal
            # UTF-8 if any character is outside the encoded alphabet.
            return piece.encode()

    def decoder(self, *, max_tokens=1 << 20, max_bytes=1 << 24):
        return _FastStream(self, max_tokens, max_bytes)

    @property
    def undefined(self):
        return self._missing
