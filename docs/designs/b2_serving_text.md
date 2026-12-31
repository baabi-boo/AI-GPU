# Concurrent serving and text streams

The [decoder](b2_serving.md) accepts token IDs and returns scored token
choices. The dispatcher serializes access to a model while interleaving
sequences from different clients. The text interfaces in this document
convert between tokens and Unicode independently of model execution.

## Worker lifetime

Provide a factory that creates a context manager yielding an unused
`Engine`. The worker enters the context once and exits after the last
in-flight model call. This gives the same thread responsibility for
opening, using and closing a native back end. With `PYTHONPATH` set as
in the [decoder instructions](b2_serving.md#paged-grouped-query-attention),
the following defines a reusable local client.

```python
from contextlib import contextmanager
from aigpu_serve import Decoder, Request, Sampling
from aigpu_serve.dispatch import Dispatcher

def generate(path, prompt_ids):
    @contextmanager
    def factory():
        with Decoder.open(path) as model, model.engine(pages=128) as engine:
            yield engine

    with Dispatcher(factory) as service:
        job = Request("one", prompt_ids, Sampling(max_tokens=16))
        with service.submit(job) as stream:
            return stream.collect()[0].require_success().tokens
```

`submit_many` atomically reserves a group of unique request IDs,
prompt tokens and output channels. The worker applies the engine's
own admission rules before the next scheduling round. Admission
errors surface on the stream. Per-request failures during execution
appear in terminal events. Use `Result.require_success()` before
using the outputs. A request timeout includes time awaiting dispatch.
The wait is cooperative. It cannot interrupt an in-flight kernel.

Consume a stream once by iteration, `async for`, `read(timeout)` or
`collect()`. Timed reads return `None` on timeout and raise `StopIteration`
at an orderly end. Cancelling a single name produces a terminal event
if it has not finished. Abandoning a group discards buffered output,
wakes readers and schedules cancellation at the next opportunity.
Name reservations last until the worker has removed all group members.

`DispatchLimits` bounds the request and input queue and the unread
event and score counts per group. A slow reader exceeding either output
limit receives `SlowReader` and loses its buffered results. Its siblings
in the same group are also cancelled. Other groups proceed. The dispatcher
releases the group on completion. Consumer-owned results are outside
the dispatch budget. `close(drain=True)` stops accepting work, drains
outstanding jobs and waits for teardown. Plain `close()` abandons
outstanding work. A timeout leaves an in-flight worker responsible for
teardown. A later close can join it.

## Tokenization

`ByteTokenizer` maps one UTF-8 byte to one token with a configurable
offset. Use it only for a checkpoint trained with that mapping. The
optional `FastTokenizer.open` loads a local `tokenizer.json` with the
`tokenizers` package. The tested package version is 0.22.2. It uses the
serialized normalizer, model, pre-tokenizer, added tokens and decoder.
It disables implicit truncation, padding and automatic special-token
insertion. Pass `bos=True` to prepend one explicit token. Undefined
model vocabulary rows are exposed via `undefined`.

Choose a chat format explicitly with `ChatTemplate`. Text messages may
have a leading system instruction, then alternating user and assistant
turns ending with the user. Text parts are concatenated without separators.

| Name | Input convention |
|---|---|
| `llama3` | BOS, start and end header controls, two newlines and trimmed text, EOT |
| `chatml` | Start control, role, newline, text, end control, newline |
| `deepseek` | BOS, optional system text, user and assistant controls, EOS after each answer |
| `plain` | Literal role, colon, space, message and newline |

All renderers leave the assistant turn open. The three control-based
formats require distinct marker IDs and verify the sequence of controls
after tokenization. No tokenizer-supplied template, Python or remote
model code runs. Check the chosen convention against the checkpoint,
especially for custom instructions, thinking markers or tool calls.

## Output semantics

`TextStream` decodes a sequence incrementally. It matches Unicode stop
strings across token boundaries, withholding any suffix which could
still become a stop. The first completed stop wins, with a preference
for the longest match ending at that position. A partial prefix flushes
on ordinary completion. If a stop cuts a token in half, only visible
text is returned and the score for that token is omitted. Byte-level
tokens can share the offset of a multibyte character. Original byte
values are included when the tokenizer exposes an unambiguous mapping.
A tokenizer that revises text already published raises an error.

Run the ordinary serving tests and the optional tokenizer comparison
from the configured build. The latter builds its own tiny ByteLevel and
WordLevel fixtures and does not require external model assets.

```sh
python3 -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_*.py'
python3 "$SRC/tests/python/aigpu_serve/tokenizer_reference.py"
```
