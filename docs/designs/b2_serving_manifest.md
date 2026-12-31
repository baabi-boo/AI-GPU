# Publishing local decoder variants

Use a manifest to serve [PEFT LoRA weights](b2_serving_adapters.md) and
their mixtures under model IDs. The base model, tokenizer, chat template
and KV capacity are shared. Choose the local decoder with either host
or native attention. Parallel execution and packed expert dispatch
require separate deployments.

## Configure the endpoint

Create a UTF-8 file `aliases.json` beside two local directories named
`first` and `second`, each holding a matching adapter configuration and
safetensors file. Replace `tiny/decoder` with the base name recorded in
the PEFT metadata. The public base ID is independent of this name.

```json
{
  "version": 1,
  "base_model": "tiny/decoder",
  "budget": {"slots": 4, "resident_bytes": 1073741824},
  "adapters": {
    "a": {"directory": "first"},
    "b": {"directory": "second"}
  },
  "models": {
    "news/v1": [{"adapter": "a"}],
    "mixed": [
      {"adapter": "a", "coefficient": 0.75},
      {"adapter": "b", "coefficient": -0.25}
    ]
  }
}
```

For a local model with a compatible tokenizer, set the
[CLI import path](b2_serving_cli.md) in a configured build. The plan
command reads the adapter weights and validates capacity before serving.

```sh
python3 -m aigpu_serve plan "$MODEL" --name local --adapter-manifest aliases.json
python3 -m aigpu_serve generate "$MODEL" --name local --adapter-manifest aliases.json \
  --variant news/v1 --prompt 'Today' --temperature 0 --max-tokens 8
python3 -m aigpu_serve serve "$MODEL" --name local --adapter-manifest aliases.json \
  --reload-adapters --port 8000
```

From another terminal, list the models and request a mixture.

```sh
curl --fail http://127.0.0.1:8000/v1/models
curl --fail http://127.0.0.1:8000/v1/completions -H 'Content-Type: application/json' \
  -d '{"model":"mixed","prompt":"Today","temperature":0,"max_tokens":8}'
```

The server only accepts IDs in the current model list. It has no remote
file loading or configuration interface. The [HTTP access controls](b2_http.md)
apply to all variants. All clients have the same model access. The
batch command accepts the same request objects, one per line. Omit the
model ID in batch or omit `--variant` in generation to use the base.

## Validation and limits

- The manifest has a 1 MiB byte limit and up to 1,024 aliases. Names
  within a mixture must be unique. At least one alias must use each
  declared adapter. Use empty objects for both tables to remove all
  variants. The base ID cannot be overridden.
- Each adapter directory must resolve inside the manifest directory.
  Use trusted, immutable local files. The optional `fingerprint` field
  on a directory entry is the lowercase SHA-256 hex string from
  `load_peft(...).fingerprint`, which covers configuration, scaling
  and normalized FP32 factors. Omitting `base_model` disables the
  expected base-name check. Check actual base weights independently.
- A coefficient defaults to one and may be negative. Ordered mixtures
  apply the [low-rank updates](b2_serving_live.md) without normalization.
- The optional `budget` defaults to 32 slots, 2 GiB of resident factors
  and `max_bindings` of 4,096. The optional `budget.limits` object takes
  the [AdapterLimits](../../python/aigpu_serve/adapters/factors.py)
  fields. Allow space for staging one complete catalog **in addition**
  to the live set, load scratch buffers, model weights, KV pages and
  Python objects. Active readers retain retired versions inside the
  resident and slot budgets. Reserve at least four times (maximum
  installed rank + 1) bytes of projection workspace.

## Apply a change

Write changed weights to a new directory. Publish a complete manifest
with an atomic rename on the same filesystem. On Linux, when started
with `--reload-adapters`, send `SIGHUP` to the server process. Signals
may coalesce. Wait for the `reloaded` record on stdout or `reload_failed`
on stderr before removing old files. The base name and capacity limits
are fixed for the lifetime of the process. A failed reload preserves
the previous catalog. A new generation reuses weights with unchanged
fingerprints. To drive reload from Python, use `Deployment.serve()`
and call `service.reload_adapters()`.

A request takes a versioned selection when its plan is created. An
adapter change between planning and admission can return a conflict.
Resubmit against the current list. Already admitted requests finish
with the old weights. Changes to coefficients or versions isolate
cached prefixes. An alias-only reassignment leaves plans already built
against unchanged weights valid. Only the manifest owner should publish
to its bank. When assembling the service manually, the endpoint and
dispatcher must use the same bank object.

The model list changes as soon as a reload commits. The adapter bank
statistics in `/metrics` and `/stats` reflect the last completed
dispatcher iteration. On an idle server they can lag until the next
request.

## Reproduce

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_adapter_manifest.py
```

The host tests include a separate loopback server process, a failed
reload followed by recovery, concurrent readers during file loading,
stale plans, retained factors, cache isolation and mixed JSONL requests.
