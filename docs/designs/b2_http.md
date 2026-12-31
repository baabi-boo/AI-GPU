# B2 local completion API

The API combines a [single model worker](b2_serving_text.md) with a
bounded loopback HTTP listener. The service uses the
[decoder](b2_serving.md) selected by its engine factory. Transport and
tokenization execute on the host. Attaching a native attention backend
does not move other decoder layers to the device. A
[local manifest](b2_serving_manifest.md) can expose LoRA variants
of the same decoder under distinct model IDs.

## Using the service

Set `PYTHONPATH` as in the decoder instructions. The following factory
loads a local checkpoint with `config.json`, one or more safetensors
shards, a `tokenizer.json` and a matching ChatML convention. The
optional tokenizer dependency is `tokenizers` with `DecodeStream`
support. The listener binds a free port. Keep both context managers
open until all requests finish.

```python
from contextlib import contextmanager
from aigpu_serve import Decoder, ModelConfig
from aigpu_serve.chat import ChatTemplate
from aigpu_serve.completions import Completions
from aigpu_serve.dispatch import Dispatcher
from aigpu_serve.http_server import HttpOptions, LocalServer
from aigpu_serve.protocol import Endpoint
from aigpu_serve.tokenizer import FastTokenizer

@contextmanager
def local_api(path):
    config = ModelConfig.load(path / "config.json")
    codec = FastTokenizer.for_model(path, config)
    endpoint = Endpoint("local/model", codec, config.context,
                        chat=ChatTemplate(codec, "chatml"))

    @contextmanager
    def factory():
        with Decoder.open(path) as model, model.engine(pages=128) as engine:
            yield engine

    with Dispatcher(factory) as owner:
        service = Completions(endpoint, owner)
        with LocalServer(service, HttpOptions(port=0)) as server:
            yield server.base_url
```

Size the page count and byte limit for the checkpoint and expected
context before use. For an application without HTTP, call
`service.complete(body, chat=True)` or iterate
`service.stream(body, chat=True)` with `stream` set to true. Close
the stream on early exit to cancel any remaining work.

| Method and path | Response |
|---|---|
| `GET /health` | Ready or unavailable |
| `GET /v1/models` | Local base model and any published variants |
| `GET /v1/models/{id}` | Model metadata including input context limit |
| `POST /v1/completions` | Text completions for one prompt or a batch |
| `POST /v1/chat/completions` | Chat completions for a text conversation |
| `POST /tokenize` | Local token IDs for text or messages |
| `POST /detokenize` | Decoded text for token IDs |
| `GET /metrics` | Prometheus text counters, gauges and HTTP histogram |
| `GET /stats` | Last completed engine snapshot and HTTP counters |

GET routes accept HEAD. POST bodies are length-delimited, uncompressed
UTF-8 JSON objects. Every request uses a new connection. Default listen
address is `127.0.0.1`. Optionally require a Bearer credential on all
paths with `HttpOptions(api_key=...)`. Credentials and contents are
excluded from transport metrics. This is a single-host test and
integration listener. It provides no traffic encryption, account
isolation, billing, tool execution or public network exposure.

## Request subset

Supply `model` and `prompt` for text. A prompt may be text, token IDs,
a list of strings or a list of lists of IDs. Chat uses `messages` in
the [configured format](b2_serving_text.md#tokenization). Include
`max_tokens` or in chat `max_completion_tokens`. The final generated
token needs no additional input position. The input and requested
output length minus one must fit the configured context. The engine
also checks actual KV page capacity.

Both routes accept `n`, `temperature`, `top_p`, `seed`, `logit_bias`,
`frequency_penalty`, `presence_penalty`, `stop` and `stream`. Text
accepts numeric `logprobs` and `echo` separately. Chat accepts boolean
`logprobs` with optional `top_logprobs`. The API reports scores after
filtering. This means a deterministic choice can have log probability
zero. Unsupported parameters raise an error. The optional `user`
field is validated and ignored. Requests share the endpoint's prefix
namespace. Use distinct services for isolated caches.

Local extensions include `top_k`, `min_p`, `min_tokens`,
`repetition_penalty`, `no_repeat_ngram_size`, `allowed_token_ids`,
`stop_token_ids`, `guided_choice`, `guided_regex`, `priority` and `timeout` in seconds.
A finite list of guided strings compiles to a token automaton. Each
string must round-trip and fit the generation limit. The automaton
permits EOS only after a complete alternative. This mode requires an
EOS token and rejects competing stop strings, allow lists and repeated
ngram bans. Prompt filters suppress undefined output rows and
nonterminal control IDs. String stops operate on decoded text.
`min_tokens` applies to token-level stops.

For a regular language use [guided regular expressions](b2_serving_guided.md#guided-regular-expressions)
with a byte-level tokenizer. Token transitions reserve space to complete
the match even when a character spans multiple tokens.

For [structured JSON](b2_serving_json.md) supply `guided_json` in either
route, or the chat `response_format` with a supported JSON schema.

## Responses and cancellation

A streaming response uses server-sent events with UTF-8 JSON in
`data:` lines and a terminal `data: [DONE]`. Idle connections get
comment heartbeats. `stream_options.include_usage` adds a final
usage-only chunk. Prompt usage counts each input once across samples
and uses the first sample's prefix hit count. Completion usage includes
selected EOS and any tokens needed to disambiguate a text stop.
Additional speculative or queued work beyond a decoded stop remains
in engine metrics only. Unread stream limits apply between the
scheduler and the network handler.

Failures before headers return an error object and HTTP status. A
failure after streaming begins sends an error event and terminator if
the connection is writable. A disconnect cancels the exchange when
the next socket write detects it. A model call already in progress
can continue to its next safe return. The server stops accepting
connections before draining handlers. Close the listener before
closing the dispatcher.

## Checks

Run from a configured RV64 build. Standard tests exercise the loopback
API with deterministic token scores and inspect byte offsets, duplicate
fields, client limits, deadlines, errors during a stream, disconnects,
concurrent completions, metrics and shutdown.

```sh
python3 -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_*.py'
python3 -W error "$SRC/tests/python/aigpu_serve/openai_reference.py"
```

The second command uses optional `openai==2.9.0` and its HTTP client
against the local listener only. It writes a two-layer checkpoint in a
temporary directory, compares four unconstrained greedy completions
between modes and exercises typed JSON and guided chat, including ten
concurrent asynchronous streams. It makes no hosted model calls.
This check establishes the tested client interactions only.
