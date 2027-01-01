# Structured JSON generation

Use JSON guidance to constrain [local generation](b2_serving_cli.md) to
compact JSON. Each token is sampled from transitions that can reach a
valid value within the remaining token budget. This requires a tokenizer
with [exact byte spellings](b2_serving_guided.md). It constrains syntax
and declared shape. Check the factual meaning of an answer separately.

## Local example

In a configured build, save a schema in `status.json`. Use a checkpoint
with a supported byte tokenizer and the decoder import path.

```json
{
  "type": "object",
  "properties": {
    "answer": {"enum": ["ok", "later"]},
    "priority": {"type": "integer", "minimum": 1, "maximum": 5},
    "ready": {"type": "boolean"}
  },
  "required": ["answer", "priority", "ready"],
  "additionalProperties": false
}
```

```sh
python3 -m aigpu_serve generate "$MODEL" --prompt 'Report the current status.' \
  --json-schema status.json --max-tokens 64 --temperature 0
```

The response contains JSON **text** in `choices[0].text`. Parse that
string to obtain the value. For chat, read `choices[0].message.content`.
For streaming, collect the content deltas until the terminal event.
Do not parse an incomplete response after a disconnect, cancellation
or execution error.

## Client interfaces

- In text or chat [HTTP](b2_http.md) and JSONL requests set `guided_json`
  to the actual schema object. No endpoint accepts paths to schema files.
- For chat, use `response_format` with `type` set to `json_schema` and
  a `json_schema` object containing `name` and `schema`. Names accept
  1–64 ASCII letters, digits, underscores and hyphens. An optional
  `description` is informational. If provided, `strict` must be true.
  Plain text responses retain their previous behavior.
- In Python use `compile_guide(json_schema(spec), codec, options)` from
  `aigpu_serve.guided`. For multiple requests, use `GuideCache(codec).json(spec, options)`
  on a retained cache. Property order is significant for graph reuse.

The following example uses the endpoint configured in the
[HTTP guide](b2_http.md) and a local OpenAI Python client. Set
`base_url` to the running service URL ending in `/v1`. Use the actual
configured key if authentication is enabled.

```python
from typing import Literal
from openai import OpenAI
from pydantic import BaseModel, Field

class Status(BaseModel):
    answer: Literal["ok", "later"]
    priority: int = Field(ge=1, le=5)
    ready: bool

with OpenAI(base_url=base_url, api_key="local", max_retries=0) as client:
    reply = client.chat.completions.parse(
        model="local/model",
        messages=[{"role": "user", "content": "Report the current status."}],
        response_format=Status, max_completion_tokens=64, temperature=0)
    print(reply.choices[0].message.parsed)
```

Some clients interpret any `length` finish as an incomplete answer.
Leave enough tokens for a final EOS after the last byte. At the exact
budget the server can return a complete value with a `length` finish.
The API rejects schemas with no reachable serialization. Use one output
constraint per request. Omit prompt echo, stop strings and n-gram bans.

## Supported subset

The compiler targets a subset of JSON Schema draft 2020-12. A supported
schema may admit other equivalent spellings or values beyond the ones
chosen for generation.

| Schema | Emitted values |
|---|---|
| `null` and `boolean` | Standard lowercase JSON literals |
| `integer` | Signed 64-bit decimal values with inclusive `minimum`, `maximum` or exclusive `exclusiveMinimum`, `exclusiveMaximum` integer bounds |
| `number` | Finite decimal numbers, up to 16 integral and 16 fractional digits, optional one- or two-digit exponent |
| `string` | UTF-8 scalars with optional `minLength` and `maxLength` in decoded characters, including escaping for quotes, backslashes and controls |
| `array` | One `items` schema, optional `minItems` and `maxItems` |
| `object` | Declared `properties` only, in declaration order. `required` is optional. Use `additionalProperties: false` or omit the keyword. |
| `const`, `enum` | Scalar values, optionally with matching type. No other validation keywords on that node. |
| `anyOf` | Union of up to 64 alternatives |
| Nullable type | Pair one type with `"null"` in a type array |
| `$defs` and `$ref` | Non-recursive references of the form `#/$defs/name` to root definitions |

The optional `title` and `description` fields are metadata. The optional
`$schema` must identify `https://json-schema.org/draft/2020-12/schema`.
Decimal literals in `const` and `enum` use the parsed binary64 value.
For example, a literal written as `0.10000000000000001` emits `0.1`.
Use strings to preserve a specific decimal spelling.
Omitted bounds on a string or array allow repetition up to the decoding
budget. Type unions other than nullable pairs, arbitrary objects,
patterns, external references and unsupported keywords are rejected.
Invalid inputs return HTTP 400. Graph capacity errors return HTTP 429.
The compiler bounds input to 65,536 compact UTF-8 bytes, 256 definitions,
128 properties per object and 1,024 visited schema nodes. The independent
[graph limits](b2_serving_guided.md#tokenization-and-completion) also
apply. A large maximum on a string can cost more states than an
unbounded repetition.

## Reproduction

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_guided_json.py
python3 -B -W error "$SRC/tests/python/aigpu_serve/schema_reference.py"
python3 -B -W error "$SRC/tests/python/aigpu_serve/openai_reference.py"
```

The second command uses `jsonschema` (tested with 4.26.0). It validates
sampled values against 24 schemas at both minimal and larger budgets.
The last command uses `openai==2.9.0` and Pydantic 2.13.4 against a
local two-layer model on loopback. Neither needs an external service.
