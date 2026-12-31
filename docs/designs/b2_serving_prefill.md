# Separate prompt and decode workers

A long common prompt can be prepared on one decoder and reused on
another. The first worker computes KV pages without projecting logits.
It writes the selected prompt state using the
[local KV format](b2_serving_kv.md). The receiving scheduler stores
a small ticket while a request waits for capacity. It reads the file
only at admission. An explicit handoff replaces the ordinary local prefix
lookup for that request. The suffix can differ between requests.

## One prompt

Set `checkpoint` to a local Llama, Qwen2 or DeepSeek decoder directory
with at least twelve vocabulary entries and ten input positions. Use
the [decoder import path](b2_serving_cli.md) and matching model options.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from aigpu_serve import Decoder, Request, Sampling
from aigpu_serve.prefill import PrefillWorker, Receiver, Ticket

job = Request("example", (1, 4, 3, 6, 5, 11, 7, 4),
              Sampling(max_tokens=3), namespace="tenant-a")
with TemporaryDirectory() as folder:
    path = Path(folder) / "prefix.kv"
    with Decoder.open(checkpoint) as source:
        with PrefillWorker(source, pages=8) as prefill:
            with prefill.prepare([job]) as batch:
                sent = batch.save(job.name, path)
                assert batch.stats.forwarded_tokens == 7
    pinned = Ticket.reopen(path, expected_digest=sent.digest)
    with Decoder.open(checkpoint) as target:
        receiver = Receiver(target)
        with target.engine(pages=16, receiver=receiver, audit=True) as engine:
            result, = engine.generate([job], prefixes={job.name: pinned})
            assert result.require_success().usage.cached_tokens == 7
            print(result.tokens, engine.snapshot()["counters"])
```

The two decoders need not share a process. Communicate `sent.digest`
over a trusted control channel and expose the same regular file to the
receiver. A process that already has the immutable ticket can pass it
directly to `engine.submit(job, prefix=sent)`. `Ticket.reopen` verifies
the entire stored record when reconstructing a ticket. After admission
the file can be retired if there are no other readers or queued users.
Deleting it before admission fails the affected request. No application
data path accepts user-supplied filenames through the HTTP API.

## Preparing groups

Use `PrefillOptions(chunk=128, batch=8, token_budget=512)` to select
per-request chunks, the maximum number of distinct sequences per
forward and the combined token count. The worker also observes the
decoder's own batch limit. It grants a chunk to each selected request,
then sends incomplete ones to the end of the queue. It reserves the
sum of private page needs even when another sequence reuses a prefix.

- Pass an iterable of requests with distinct names to `worker.prepare`.
  `leave` defaults to 1. Increase it to omit a longer prompt suffix.
  Each request must have a nonempty transferred prefix and at least one
  uncached token. The decoder needs that final input to compute logits.
- The shortest request deadline bounds group preparation. A failed
  group releases its live sequences and adapter leases. Successfully
  computed full pages can remain in the worker's optional prefix index.
- Inside the context, `batch[name]` describes the precomputed token
  count, reused positions, adapter versions, namespace and page count.
  `batch.stats` reports the group totals. Its elapsed time excludes
  file writes and model fingerprinting.
- `batch.save(name, path)` publishes one file and returns its ticket.
  Each save is a separate transaction. A later error does not remove
  previously published files. `batch.send(name, stream)` writes the
  same prefix to a blocking binary stream and returns a receipt.
  The scheduler consumes files. Use the lower-level KV API for streams.
- Enable `prefix_pages` to retain full prompt pages for later groups.
  Compression is per page. Set `PrefillOptions(compression=3)` for
  zlib level three when it reduces stored size.

## Decode admission and identity

Enable transfer explicitly by passing `receiver=Receiver(target)` to
the target engine. Submit a mix of ordinary and transferred prompts
with `engine.submit_many(jobs, prefixes=tickets)`. Use request names as
keys and omit requests without tickets. A ticket may be used more than
once. The scheduler still reserves each complete context independently.
It checks ticket metadata before publishing a group. A queued cancellation
opens no file. A missing, replaced, corrupt or mismatched prefix at
admission fails only that request. After disk reads the engine checks
deadlines again before invoking the decoder. End-to-end timing includes
the time spent on a failed read.

A worker and receiver independently fingerprint the decoded weights
one bounded tile at a time. This costs a complete weight scan at
construction. Identical effective weights can come from different
shard sets. Each signature includes model configuration, options,
NumPy version, tile size and the attention implementation. Native
attention also binds library and kernel bytes, driver selection and
launch settings. Keep source weights and native artifacts immutable
throughout their lifetime. Use compatible builds, platforms and math
libraries. The signature cannot establish identical floating-point
results across platforms or batch shapes.

Use the local decoder with host or serial native attention. Parallel
and packed expert decoder subclasses are outside this path. Pass a
matching adapter catalog to each worker for [adapted requests](b2_serving_live.md).
Both catalogs must agree on the selected version, factor content and
ordered coefficients. A catalog change after queueing cannot redirect
the pinned request. Base and adapted prefixes use separate encoded
namespaces, even when a base worker has no catalog. Supply the original
request namespace on both workers. The scope in the ticket is derived
metadata. A model fingerprint does not authorize a tenant.
Use a private directory and a distinct namespace for each trust domain.

The receiver counts `prefix_imports`, `prefix_import_bytes`,
`prefix_import_tokens` and `prefix_import_errors`. The ordinary
`cached_tokens` metric includes imported tokens. The model's forward
token counts include only local work. These are software measurements.

## Automatic prefix selection

An operator can preload an inventory of reusable prefixes at service
startup. Use a private local directory for a single model configuration.
Different namespaces and adapter selections can share the index. Do not
include prompts that a caller in the same namespace should not discover
through the reported cached-token count. The local HTTP service shares
one trust domain.

```sh
work=$(mktemp -d)
python3 -m aigpu_serve prefill "$MODEL" --ids 1,4,3,6 --output "$work/short.kv"
python3 -m aigpu_serve prefill "$MODEL" --ids 1,4,3,6,5,3,7 --output "$work/long.kv"
python3 -m aigpu_serve prefix-index "$work/library.json" short.kv long.kv --durable
python3 -m aigpu_serve prefix-index "$work/library.json" --verify
python3 -m aigpu_serve generate "$MODEL" --ids 1,4,3,6,5,3,9 --max-tokens 3 \
  --prefix-index "$work/library.json" --prefix-saving 4
```

The first prefix covers three input positions and the second covers
six. The last command selects six because it saves at least four
additional tokens over the empty in-memory cache. A prompt of exactly
six matching tokens would have to leave its final token for decode.
Only the three-token prefix would then fit, below the requested threshold.

### Building and verifying the inventory

Run `prefix-index FILE NAME...` with simple filenames relative to the
index directory. Use ASCII letters or digits, dots, hyphens and
underscores. Start with a letter or digit. Each filename is at most 192
characters. Subdirectories and final symlinks are disallowed. The builder
reads and verifies every record. It rejects duplicate names, duplicate
prompts in a single scope, mixed identities, incompatible cache geometry
and inconsistent vocabulary sizes. `--total-bytes` sets the aggregate file
budget at creation or verification.

The index names each archive and its expected digest in deterministic
order. It contains no KV tensors or prompts. The builder creates a new
file without replacing an existing one. `--durable` syncs the inventory
and its parent directory. Use the prefill durability option for the KV
files themselves. A failed sync can leave a published file visible.
Do not edit or reformat the index. Use the reported `sha256` with
`--index-sha256` to pin the index when verifying or loading it.

The defaults allow 1 MiB of index bytes, 4,096 entries, 4,194,304 total
tokens, 4 GiB of archive files and 16 GiB of decoded page capacity across
the library. Every record also obeys the individual KV transfer limits.
Both totals charge shared prompt segments in every file. The resident
search structure stores compressed paths of token IDs and pinned tickets.
It has at most twice as many vertices as entries. Startup reads the
archives sequentially without retaining tensor pages. Rebuild for changes
and restart the service with the new index. A running service keeps its
own snapshot and still needs access to the original archives.

### Using the index

`--prefix-index FILE` enables automatic selection for `generate`, `batch`
and `serve`. The `plan` command verifies the catalog, reports its size and
checks the vocabulary. It leaves `model_identity_checked` false because
it does not open a live model. Engine startup computes the actual model
fingerprint and rejects mismatches. `--prefix-saving N` sets the minimum
additional tokens over a live prefix hit. It defaults to one. Choose
`--prefix-archive` or `--prefix-index` for single-command generation.

At admission the scheduler finds the longest eligible prefix within the
pinned adapter and namespace. An in-memory match of equal or greater
length wins. The engine reads a selected file and checks it again. An
unavailable or changed selected file fails the affected request. A
catalog miss falls through to ordinary cache lookup. Queue cancellation
and deadlines have the same behavior as for explicit tickets. Use
`prefix_catalog_selected`, `prefix_catalog_misses` and
`prefix_catalog_declined` for the decisions. A selected record may
still fail import. The import counters track those results separately.

Pass `Receiver(model, catalog=library, minimum_saving=4)` with a library
from `PrefixCatalog.open(path)` or `PrefixCatalog.build(directory, names)`.
The receiver and library must use matching transfer limits. For a
deployment set `prefix_catalog=CatalogSource(path, expected_digest=digest)`
on `Deployment`. These classes live in `aigpu_serve.prefill`. Python
callers can override a lookup with an explicit ticket, including on
`Dispatcher.submit` and `Completions.start`. The latter applies the
same ticket to all choices. No public request field selects a file.

Use [prefix placement](b2_serving_placement.md) to select files for a
smaller inventory from a sample of prompts and estimated RAM hits.

## Reproduction

The first suite includes rollback, cancellation while queued, deadline
expiry during I/O, adapter replacement and speculative decode. The second
launches separate prefill and resume processes, then compares two
distinct continuations with ordinary host generation. It uses small
random local weights. For the native command provide matched RV64
attention artifacts and the SimX runtime on the library path.

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_prefill.py
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p 'test_prefix_*.py'
python3 -B -W error "$SRC/tests/python/aigpu_serve/prefill_process.py"
VORTEX_DRIVER=simx VORTEX_CP_POLL_TIMEOUT_S=60 \
  python3 -B -W error "$SRC/tests/python/aigpu_serve/prefill_process.py" "$LIBRARY" "$IMAGE"
```
