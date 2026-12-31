# SPDX-License-Identifier: Apache-2.0
"""Local, explicit text-only chat renderers for supported model families."""

from __future__ import annotations

from dataclasses import dataclass

from .errors import InvalidModel, boolean, check, integer
from .tokenizer import Tokenizer, text


@dataclass(frozen=True, slots=True)
class Message:
    role: str
    content: str

    def __post_init__(self):
        check(self.role in ("system", "user", "assistant"), "invalid message role")
        text(self.content, "message content", maximum=1 << 24, empty=True)

    @classmethod
    def parse(cls, row, limit):
        check(isinstance(row, dict) and row.keys() == {"role", "content"},
              "a chat message needs role and content")
        value = row["content"]
        if isinstance(value, list):
            check(1 <= len(value) <= 256, "invalid content part count")
            parts = []
            size = 0
            for part in value:
                check(isinstance(part, dict) and part.keys() == {"type", "text"} and
                      part["type"] == "text", "only text message parts are supported")
                piece = text(part["text"], "message part", maximum=limit, empty=True)
                size += len(piece.encode())
                check(size <= limit, "chat content too large")
                parts.append(piece)
            value = "".join(parts)
        return cls(row["role"], text(value, "message content", maximum=limit, empty=True))


def messages(raw, *, limit=1 << 20, max_messages=1024):
    limit = integer(limit, "message byte limit", 1, 1 << 24)
    max_messages = integer(max_messages, "message count limit", 1, 1 << 16)
    check(isinstance(raw, (list, tuple)) and 1 <= len(raw) <= max_messages,
          "expected a nonempty message list within limits")
    result = []
    total = 0
    next_role = "user"
    for i, item in enumerate(raw):
        msg = item if isinstance(item, Message) else Message.parse(item, limit)
        total += len(msg.content.encode())
        check(total <= limit, "conversation too large")
        if not i and msg.role == "system":
            result.append(msg)
            continue
        check(msg.role == next_role, f"expected a {next_role} turn at message {i}")
        result.append(msg)
        next_role = "assistant" if next_role == "user" else "user"
    check(next_role == "assistant", "conversation must end with a user message")
    return tuple(result)


@dataclass(frozen=True, slots=True)
class ChatPrompt:
    ids: tuple[int, ...]
    eos: tuple[int, ...]
    template: str
    turns: int


@dataclass(frozen=True, slots=True)
class _Layout:
    start: str
    separator: str
    end: str
    newline: str
    bos: bool

    @property
    def controls(self):
        return (self.start, self.end) if self.separator == "\n" else (
            self.start, self.separator, self.end)


_LLAMA = _Layout("<|start_header_id|>", "<|end_header_id|>", "<|eot_id|>", "", True)
_CHATML = _Layout("<|im_start|>", "\n", "<|im_end|>", "\n", False)
_USER = "<｜User｜>"
_ASSISTANT = "<｜Assistant｜>"
_EOS = "<｜end▁of▁sentence｜>"
_LAYOUTS = {"llama3": _LLAMA, "chatml": _CHATML}


class ChatTemplate:
    """A selected prompt convention. Never evaluate checkpoint-supplied scripts."""

    formats = ("llama3", "chatml", "deepseek", "plain")

    def __init__(self, tokenizer, name, *, bos=None, system=None):
        check(isinstance(tokenizer, Tokenizer), "expected a tokenizer")
        check(name in self.formats, "unknown chat template", InvalidModel)
        self.tokenizer = tokenizer
        self.name = name
        self.system = text(system, "default system prompt", maximum=1 << 20) if system is not None else None
        self.layout = _LAYOUTS.get(name)
        self.markers = {}
        if self.layout is not None:
            controls = self.layout.controls
            terminal = self.layout.end
            default_bos = self.layout.bos
        elif name == "deepseek":
            controls = (_USER, _ASSISTANT, _EOS)
            terminal = _EOS
            default_bos = True
        else:
            controls = ()
            terminal = None
            default_bos = False
        for marker in controls:
            token = tokenizer.marker(marker)
            check(token is not None and token not in self.markers.values(),
                  f"tokenizer lacks a distinct {marker} control", InvalidModel)
            self.markers[marker] = token
        self.bos = default_bos if bos is None else boolean(bos, "prepend BOS")
        check(not self.bos or tokenizer.bos is not None,
              "chat template requires a BOS token", InvalidModel)
        stops = set(tokenizer.eos)
        if terminal is not None:
            stops.add(self.markers[terminal])
        self.eos = tuple(sorted(stops))

    @classmethod
    def for_model(cls, tokenizer, config, **kwargs):
        if config.family == "llama":
            return cls(tokenizer, "llama3", **kwargs)
        if config.family.startswith("qwen2"):
            return cls(tokenizer, "chatml", **kwargs)
        if config.family.startswith("deepseek"):
            return cls(tokenizer, "deepseek", **kwargs)
        raise InvalidModel("no chat template for this model")

    def _turns(self, raw, byte_limit):
        turns = messages(raw, limit=byte_limit)
        if turns[0].role != "system" and self.system is not None:
            turns = (Message("system", self.system), *turns)
        for message in turns:
            check(all(marker not in message.content for marker in self.markers),
                  "message contains a reserved chat delimiter")
        return turns

    def _render(self, turns):
        if self.name == "plain":
            for msg in turns:
                yield f"{msg.role}: {msg.content}\n"
            yield "assistant: "
            return
        if self.name == "deepseek":
            for msg in turns:
                if msg.role == "system":
                    yield msg.content
                elif msg.role == "user":
                    yield _USER + msg.content
                else:
                    yield _ASSISTANT + msg.content + _EOS
            yield _ASSISTANT
            return
        layout = self.layout
        spacing = "\n\n" if self.name == "llama3" else ""
        for msg in turns:
            value = msg.content.strip() if self.name == "llama3" else msg.content
            yield layout.start + msg.role + layout.separator + spacing + value
            yield layout.end + layout.newline
        yield layout.start + "assistant" + layout.separator + spacing

    def encode(self, raw, *, limit, byte_limit=1 << 20):
        turns = self._turns(raw, byte_limit)
        rendered = "".join(self._render(turns))
        ids = self.tokenizer.encode(rendered, limit=limit, bos=self.bos)
        check(ids, "empty chat prompt")
        if self.markers:
            expected = []
            if self.bos:
                expected.append(self.tokenizer.bos)
            if self.name == "deepseek":
                for msg in turns:
                    if msg.role == "user":
                        expected.append(self.markers[_USER])
                    if msg.role == "assistant":
                        expected.extend((self.markers[_ASSISTANT], self.markers[_EOS]))
                expected.append(self.markers[_ASSISTANT])
            else:
                start = self.markers[self.layout.start]
                header = [start]
                if self.name == "llama3":
                    header.append(self.markers[self.layout.separator])
                for _ in turns:
                    expected.extend(header)
                    expected.append(self.markers[self.layout.end])
                expected.extend(header)
            actual = [token for token in ids if token in self.tokenizer.control]
            check(actual == expected, "unexpected control tokens in chat prompt")
        return ChatPrompt(ids, self.eos, self.name, len(turns))
