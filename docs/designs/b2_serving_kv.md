# Moving KV state between local decoders

`aigpu_serve.kv_io` transfers the key and value pages for one sequence
between compatible [decoder caches](b2_serving.md). It can copy a strict
prefix ending inside a page. Both hosts must agree on the effective
weights, adapter versions, position rules, numerical path and token IDs.
No token sampling history or saved logits travel with these pages. To
continue a prompt from its final position, transfer all but the last
token and run the decoder on the uncached suffix.

## Example

This example builds a small INT8 cache with synthetic K and V vectors.
Run from a configured build with the [usual Python path](b2_serving_cli.md).

```python
from io import BytesIO
import numpy as np
from aigpu_serve import Cache, Geometry
from aigpu_serve.kv_io import send, receive

geometry = Geometry(1, 1, 4, 2, page_size=2, dtype="i8")
binding = {"identity": "decoder-build-17", "namespace": "tenant-a"}
with Cache(geometry, 3, vocab=32, context=6) as source:
    source.create("seq", namespace=binding["namespace"])
    with source.begin({"seq": (11, 12, 13, 14)}) as update:
        update.write_batch(0, np.ones((4, 1, 4), "f4"), np.ones((4, 1, 2), "f4"))
    wire = BytesIO()
    sent = send(wire, source, "seq", identity=binding["identity"], length=3, compression=1)

wire.seek(0)
with Cache(geometry, 2, vocab=32, context=6) as worker:
    received = receive(wire, worker, "restored", prompt=(11, 12, 13, 15),
                       expected_digest=sent.digest, **binding)
    assert received == sent
    assert worker.ids("restored") == (11, 12, 13)
    worker.audit()
    print(received.as_record())
```

Use a trusted input and output directory. `save(path, cache, name, ...)`
takes the same export options as `send` and creates a private regular
file. It fails if the name already exists. `replace=True` requests an
atomic replacement of a regular file. `durable=True` syncs the complete
file and parent directory. An error syncing the directory can leave a
visible file with uncertain crash durability. `load(path, cache, name,
...)` takes the same binding and digest arguments as `receive`. It
rejects symlinks and nonregular files. `open_archive(path)` pins a file
descriptor across replacement. Inside its context inspect the reader's
`manifest`, then call exactly one of `verify`, `decode` or `restore`.

## Operator responsibilities

- Treat an archive like the original prompt and model state. Restrict
  filesystem access. Do not accept it from an inference client. The
  caller-supplied `identity` must name the actual model revision and
  computation. `namespace` separates trust domains and any adapter
  variants. Reusing either identifier for incompatible state is unsafe.
- The checksum detects corruption. It does not authenticate the sender.
  A trusted `expected_digest` additionally pins the exact record.
  The default checks for end of stream. Use `require_eof=False` only
  for multiple frames on a blocking stream with its own session framing.
  The wire limit counts bytes in one record. End-of-stream validation
  may read one additional byte to detect and reject trailing input.
  Abort the session on any error. Discard partial writes.
- `TransferLimits` independently bounds token count, page count,
  bytes per page, total resident bytes and wire bytes. The sender and
  receiver stage page-sized buffers plus token IDs. Compression can
  reduce the wire size. It cannot reduce the destination page count.
  `decode` materializes a detached image. Use `encode` on an existing
  [checkpoint](../../python/aigpu_serve/cache.py) for the inverse.
- The sender uses `Cache.snapshot_pages` to hold a stable view for the
  transfer. Unused positions are zeroed and INT8 padding scales set to
  one, even when a different sequence owns later data in the same page.
  The receiver checks model identity, namespace, geometry, vocabulary,
  context and optionally exact prompt prefix before reserving pages.
  It publishes a sequence after the whole transfer passes. A late read,
  checksum or numerical error releases all reserved pages. Reservation
  may evict unused local prefixes. Existing live sequences survive.

## Wire layout, version 1

All integers are unsigned little endian. Metadata uses compact UTF-8
JSON with the exact field order from `Manifest.metadata()`. Fields
identify the model, namespace, vocabulary and geometry. No file paths
or executable objects are encoded.

| Part | Representation |
|---|---|
| Header | ASCII `AIGPKV1` and LF, metadata length and token count as two 32-bit words |
| Metadata and IDs | Up to 8,192 bytes of metadata then one 32-bit ID per token |
| Header digest | 32 binary bytes of SHA-256 over all preceding data |
| Each page | Zero-based 32-bit ordinal, one-byte codec, 32-bit stored length and payload |
| Trailer | 32 binary bytes of SHA-256 over all preceding data including the header digest |

Codec 0 is raw. Codec 1 is one zlib stream, used only if strictly smaller
than the original. Expansion must consume exactly one frame and produce
exactly one physical page. Each page stores keys then values in C order
by layer, position, head and channel. INT8 adds separate FP32 key and
value scale planes with a single channel. BF16 travels as 16-bit words.
Page count is derived from token count and geometry. Empty prefixes are
valid at this layer. The receipt's digest is the hexadecimal trailer.

## Verification

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_kv_io.py
```

The suite compares decoded storage, checks the layout with a separate
byte reader and truncates and corrupts a compressed record at every byte.
Two local Llama and DeepSeek V2 decoders also split an eleven-token prompt
after position seven. The second model runs only the final four positions.
Those logits are compared exactly against uninterrupted inference on the
same host in all four cache formats. This establishes no network throughput
or accelerator memory transport claim.
